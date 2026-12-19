from ai.backends.exchange import AIError, ModelReply, ModelRequest

import base64
import contextlib
import json
import re
import secrets

import ai.backends.exchange
import ai.backends.wav


# Asks one of Google's models and fills reply with the answer. Calls are sent back without ids, since Google doesn't
# always give them.
def ask(request: ModelRequest, reply: ModelReply):

    def build_content(message: dict) -> list[dict]:
        text, files = ai.backends.exchange.split(message)
        parts = [{"inline_data": {"mime_type": file["mime_type"], "data": file["data"]}} for file in files]
        return [*parts, {"text": text}] if text else parts

    def build_conversation() -> list:
        import google.genai.types

        sent = []
        for number, message in enumerate(request.messages):
            role = message["role"]
            given = message.get("native")
            asked = message.get("calls") or []
            text = message.get("content", "")
            # Tool results are sent as a user's turn, so a user's message right after them, like one sent while the
            # tools ran, joins that turn.
            if role == "user" and number and request.messages[number - 1]["role"] == "tool":
                sent[-1]["parts"] += build_content(message)  # ty: ignore
            elif role == "tool":
                parts = [
                    {
                        "function_response": {
                            "name": result["name"],
                            "response": {"error" if result.get("failed") else "output": result["content"]},
                        }
                    }
                    for result in message["results"]
                ]
                sent.append({"role": "user", "parts": parts})
            elif (
                role == "assistant"
                and given
                and (given["provider"], given["model"]) == (request.provider, request.model)
            ):
                # Thought signatures are bytes kept as base64 text, which only parsing from JSON turns back into bytes.
                answered = json.dumps({"role": "model", "parts": given["items"]})
                sent.append(google.genai.types.Content.model_validate_json(answered))
            elif role == "assistant" and asked:
                parts = [{"text": text}] if text else []
                parts += [{"function_call": {"name": call["name"], "args": call["arguments"] or {}}} for call in asked]
                sent.append({"role": "model", "parts": parts})
            else:
                sent.append({"role": "model" if role == "assistant" else "user", "parts": build_content(message)})
        return sent

    def build_config() -> dict:
        config = {"system_instruction": request.instructions}
        if request.effort:
            config["thinking_config"] = {"thinking_level": request.effort}
        # Google's models can't search the web while they have function tools to call.
        if request.tools:
            declarations = [
                {"name": tool["name"], "description": tool["description"], "parameters_json_schema": tool["parameters"]}
                for tool in request.tools
            ]
            config["tools"] = [{"function_declarations": declarations}]
        elif request.search_is_allowed:
            config["tools"] = [{"google_search": {}}]
        return config

    # Google searches before it writes, but reports the searches only while it writes or once it's done. So they show
    # wherever the text has got to, and start no paragraph.
    def take_grounding(grounding):
        for query in (grounding.web_search_queries or []) if grounding else []:
            if query not in queries:
                queries.append(query)
                request.searched(query, False)  # ty: ignore
                request.searched(query, True)  # ty: ignore
        for source in (grounding.grounding_chunks or []) if grounding else []:
            if source.web and source.web.uri:
                reply.sources.setdefault(source.web.uri, source.web.title or source.web.uri)

    config = build_config()
    queries = []
    # The cited pages as {address: title}. The model gives them apart from its text.
    usage = None
    parts = []
    stream = request.client.models.generate_content_stream(  # ty: ignore
        model=request.model, contents=build_conversation(), config=config
    )
    with contextlib.closing(stream):
        for chunk in stream:
            if request.stopped():  # ty: ignore
                break
            if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                raise AIError("The request was declined.")
            # Each piece says how many tokens the answer has used so far.
            usage = chunk.usage_metadata or usage
            candidate = chunk.candidates[0] if chunk.candidates else None
            if candidate is None:
                continue
            take_grounding(candidate.grounding_metadata)
            for part in (candidate.content.parts or []) if candidate.content else []:
                parts.append(part)
                if part.text and not part.thought:
                    reply.take(part.text)
            if candidate.finish_reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"):
                raise AIError("The request was declined.")
            if candidate.finish_reason == "MAX_TOKENS":
                reply.truncated = True
    if usage and usage.total_token_count:
        request.tokens_used(usage.total_token_count)  # ty: ignore
    items = [part.model_dump(mode="json", exclude_none=True) for part in parts]
    reply.native = {"provider": request.provider, "model": request.model, "items": items}
    if not reply.truncated:
        reply.calls.extend(
            {
                "id": part.function_call.id or f"call-{secrets.token_hex(4)}",
                "name": part.function_call.name,
                "arguments": dict(part.function_call.args or {}),
            }
            for part in parts
            if part.function_call
        )


# Google's API doesn't say which levels a model takes, so "default" sends none.
EFFORTS = ["default", "minimal", "low", "medium", "high", "xhigh"]


def make_client(key: str, url: str):
    # Imported on first use, since loading it would slow every app's start.
    import google.genai

    # Its timeout is in milliseconds.
    return google.genai.Client(api_key=key, vertexai=False, http_options={"timeout": 60_000})


def list_models(client) -> list[dict]:
    # Google also lists models for images, speech, music, video and embeddings, and pinned copies of others. Gemma
    # models take no instructions, which every question is sent with.
    unusable = re.compile(r"image|veo|lyria|tts|audio|live|embed|aqa|robotics|computer-use|gemma|-\d{3}$")
    # Google doesn't say when a model was made, so models are sorted by version, like the 3.1 in gemini-3.1-pro.
    version = re.compile(r"-(\d+(?:\.\d+)?)-")
    listed = sorted(
        client.models.list(),
        key=lambda info: float(found[1]) if (found := version.search(info.name or "")) else 0,
        reverse=True,
    )
    models = []
    for info in listed:
        model = (info.name or "").removeprefix("models/")
        if "generateContent" not in (info.supported_actions or []) or unusable.search(model):
            continue
        # Gemini 2.5 and older take a thinking budget in tokens, not a level, so they get no efforts.
        levels = info.thinking and not re.match(r"gemini-[12]\.", model)
        models.append(
            {
                "id": model,
                "name": info.display_name or model,
                "efforts": EFFORTS if levels else [],
                "adaptive": False,
                "search": True,
                "context": info.input_token_limit,
            }
        )
    return models


VOICES = [
    "Achernar",
    "Achird",
    "Algenib",
    "Algieba",
    "Alnilam",
    "Aoede",
    "Autonoe",
    "Callirrhoe",
    "Charon",
    "Despina",
    "Enceladus",
    "Erinome",
    "Fenrir",
    "Gacrux",
    "Iapetus",
    "Kore",
    "Laomedeia",
    "Leda",
    "Orus",
    "Puck",
    "Pulcherrima",
    "Rasalgethi",
    "Sadachbia",
    "Sadaltager",
    "Schedar",
    "Sulafat",
    "Umbriel",
    "Vindemiatrix",
    "Zephyr",
    "Zubenelgenubi",
]
# The prompt sent with audio to transcribe it.
TRANSCRIBING_INSTRUCTIONS = (
    "Transcribe the speech in this audio exactly as it's said. Reply with only the transcript, or with nothing if no "
    "one speaks."
)


# What was said in a WAV file.
def hear(client, key: str, model: str, language: str, data: bytes) -> str:
    import google.genai.types

    audio = google.genai.types.Part.from_bytes(data=data, mime_type="audio/wav")
    reply = client.models.generate_content(model=model, contents=[audio, TRANSCRIBING_INSTRUCTIONS])
    return (reply.text or "").strip()


# Text said in a voice, as mono 16-bit samples and their rate.
def say(client, key: str, model: str, voice: str, text: str) -> tuple[bytes, int]:
    interaction = client.interactions.create(
        model=model,
        input=text,
        response_format={"type": "audio"},
        generation_config={"speech_config": [{"voice": voice}]},
        api_version="v1beta",
    )
    audio = interaction.output_audio
    if audio is None or not audio.data:
        raise AIError("Google gave no voice.")
    data = base64.b64decode(audio.data)
    if data[:4] == b"RIFF":
        return ai.backends.wav.read(data)
    return data, audio.sample_rate or 24000
