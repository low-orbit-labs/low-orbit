from ai.backends.exchange import AIError, ModelReply, ModelRequest

import base64
import json
import re

import ai.backends.exchange
import ai.markdown


# Asks one of OpenAI's or xAI's models through the Responses API, and fills reply with the answer. These models link
# their sources in the text itself.
def ask(request: ModelRequest, reply: ModelReply):

    def build_content(message: dict) -> str | list[dict]:
        text, files = ai.backends.exchange.split(message)
        parts = []
        for file in files:
            url = f"data:{file['mime_type']};base64,{base64.b64encode(file['data']).decode()}"
            if file["mime_type"].startswith("image/"):
                parts.append({"type": "input_image", "image_url": url, "detail": "auto"})
            else:
                parts.append({"type": "input_file", "filename": file["name"], "file_data": url})
        if not parts:
            return text
        return [*parts, {"type": "input_text", "text": text}] if text else parts

    def build_conversation() -> list[dict]:
        sent = []
        for message in request.messages:
            role = message["role"]
            given = message.get("native")
            asked = message.get("calls") or []
            text = message.get("content", "")
            if role == "tool":
                sent += [
                    {"type": "function_call_output", "call_id": result["id"], "output": result["content"]}
                    for result in message["results"]
                ]
            elif (
                role == "assistant"
                and given
                and (given["provider"], given["model"]) == (request.provider, request.model)
            ):
                sent += given["items"]
            elif role == "assistant" and asked:
                if text:
                    sent.append({"role": "assistant", "content": text})
                sent += [
                    {
                        "type": "function_call",
                        "call_id": call["id"],
                        "name": call["name"],
                        "arguments": json.dumps(call["arguments"] or {}),
                    }
                    for call in asked
                ]
            else:
                sent.append({"role": role, "content": build_content(message)})
        return sent

    def build_arguments() -> dict:
        arguments = {}
        if request.effort:
            arguments["reasoning"] = {"effort": request.effort}
        offered = [
            {
                "type": "function",
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["parameters"],
                "strict": False,
            }
            for tool in request.tools
        ]
        if request.search_is_allowed:
            offered.append({"type": "web_search"})
        if offered:
            arguments["tools"] = offered
        # A model resumes its thinking after tool calls only if the thinking is sent back. The answer isn't stored, so
        # the thinking has to come encrypted. xAI's models don't give theirs.
        if request.tools and request.provider == "openai":
            arguments["include"] = ["reasoning.encrypted_content"]
        return arguments

    # Records the finished answer: the tokens it used, whether it was cut short, and its calls.
    def record_response(event):
        if event.response.usage:
            request.tokens_used(event.response.usage.total_tokens)  # ty: ignore
        details = event.response.incomplete_details
        if details and details.reason == "max_output_tokens":
            reply.truncated = True
        output = [
            item
            for item in event.response.output
            if item.type in ("message", "function_call") or (item.type == "reasoning" and item.encrypted_content)
        ]
        items = [item.to_dict(mode="json") for item in output]
        reply.native = {"provider": request.provider, "model": request.model, "items": items}
        if event.type == "response.completed":
            reply.calls.extend(
                {
                    "id": item.call_id,
                    "name": item.name,
                    "arguments": ai.backends.exchange.parse_arguments(item.arguments),
                }
                for item in output
                if item.type == "function_call"
            )

    arguments = build_arguments()
    stream = request.client.responses.create(  # ty: ignore
        model=request.model,
        input=[{"role": "system", "content": request.instructions}, *build_conversation()],
        stream=True,
        # The whole chat is sent each time, so the provider needn't store the answer.
        store=False,
        **arguments,
    )
    with stream:
        for event in stream:
            if request.stopped():  # ty: ignore
                break
            if event.type == "response.output_text.delta":
                reply.take(event.delta)
            # A search's query arrives only once the search is done. A call that opens a page has no query.
            elif event.type == "response.output_item.added" and event.item.type == "web_search_call":
                reply.after_search = True
                request.searched("", False)  # ty: ignore
            elif event.type == "response.output_item.done" and event.item.type == "web_search_call":
                action = getattr(event.item, "action", None)
                queries = getattr(action, "queries", None) or [""]
                request.searched(getattr(action, "query", None) or queries[0], True)  # ty: ignore
            elif event.type == "response.refusal.delta":
                raise AIError("The request was declined.")
            elif event.type == "response.failed":
                problem = event.response.error.message if event.response.error else "the answer failed"
                raise AIError(f"{request.source} returned an error: {ai.markdown.escape(problem)}")
            elif event.type in ("response.completed", "response.incomplete"):
                record_response(event)


# OpenAI's and xAI's APIs don't say which models take an effort, so "default" sends none.
EFFORTS = ["default", "low", "medium", "high"]


def make_client(key: str, url: str):
    # Imported on first use, since loading it would slow every app's start.
    import openai

    return openai.OpenAI(api_key=key, base_url=url, timeout=60.0)


def list_models(client) -> list[dict]:
    # OpenAI and xAI list every model, including those for images, speech and embeddings, and dated copies.
    unusable = re.compile(
        r"audio|realtime|tts|transcribe|whisper|image|dall-e|sora|embed|moderation|search|computer-use|"
        r"codex|instruct|davinci|babbage|-pro\b|-\d{4}-\d{2}-\d{2}$"
    )
    listed = sorted(client.models.list(), key=lambda model: getattr(model, "created", 0) or 0, reverse=True)
    # They don't say which models can search. A model that can't fails when it's asked to.
    return [
        {"id": model.id, "name": model.id, "efforts": EFFORTS, "adaptive": False, "search": True}
        for model in listed
        if not unusable.search(model.id)
    ]
