import contextlib
import json
import secrets

import google.genai.types

import ai.exchange
import ai.llm


# Asks one of Google's models and gives the answer's text. Calls are sent without their ids, which it doesn't always
# give.
def ask(request, reply):
    def content(message):
        text, files = ai.exchange.split(message)
        parts = [{"inline_data": {"mime_type": file["type"], "data": file["data"]}} for file in files]
        return [*parts, {"text": text}] if text else parts

    def conversation():
        sent = []
        for number, message in enumerate(request.messages):
            role = message["role"]
            given = message.get("native")
            asked = message.get("calls") or []
            text = message.get("content", "")
            # A user's message that follows the tools' results, as one sent while they ran, goes in the same turn as
            # them, since those are sent as the user's.
            if role == "user" and number and request.messages[number - 1]["role"] == "tool":
                sent[-1]["parts"] += content(message)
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
                # Its thoughts' signatures are bytes, kept as base64 text, which only its JSON is read back from.
                answered = json.dumps({"role": "model", "parts": given["items"]})
                sent.append(google.genai.types.Content.model_validate_json(answered))
            elif role == "assistant" and asked:
                parts = [{"text": text}] if text else []
                parts += [{"function_call": {"name": call["name"], "args": call["arguments"] or {}}} for call in asked]
                sent.append({"role": "model", "parts": parts})
            else:
                sent.append({"role": "model" if role == "assistant" else "user", "parts": content(message)})
        return sent

    config = {"system_instruction": request.instructions}
    if request.effort:
        config["thinking_config"] = {"thinking_level": request.effort}
    # Its models can't search the web while they have tools of their own to call.
    if request.tools:
        declarations = [
            {"name": tool["name"], "description": tool["description"], "parameters_json_schema": tool["parameters"]}
            for tool in request.tools
        ]
        config["tools"] = [{"function_declarations": declarations}]
    elif request.search:
        config["tools"] = [{"google_search": {}}]
    queries = []
    # The titles of the pages it cites, by their addresses, which it gives apart from its text.
    sources = {}
    usage = None
    parts = []
    length = False
    stream = request.client.models.generate_content_stream(model=request.model, contents=conversation(), config=config)
    with contextlib.closing(stream):
        for chunk in stream:
            if request.stopped():
                break
            if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                raise ai.llm.AIError("The request was declined.")
            # Each piece says how many tokens the answer has used so far.
            usage = chunk.usage_metadata or usage
            candidate = chunk.candidates[0] if chunk.candidates else None
            if candidate is None:
                continue
            # Its searches are made before it writes, but they're only told of as it goes on, or once it's done, so
            # they show where it has got to by then, and start no paragraph.
            grounding = candidate.grounding_metadata
            for query in (grounding.web_search_queries or []) if grounding else []:
                if query not in queries:
                    queries.append(query)
                    request.searched(query, False)
                    request.searched(query, True)
            for source in (grounding.grounding_chunks or []) if grounding else []:
                if source.web and source.web.uri:
                    sources.setdefault(source.web.uri, source.web.title or source.web.uri)
            for part in (candidate.content.parts or []) if candidate.content else []:
                parts.append(part)
                if part.text and not part.thought:
                    reply.take(part.text)
            if candidate.finish_reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"):
                raise ai.llm.AIError("The request was declined.")
            if candidate.finish_reason == "MAX_TOKENS":
                length = True
                request.truncated()
    if usage and usage.total_token_count:
        request.spend(usage.total_token_count)
    items = [part.model_dump(mode="json", exclude_none=True) for part in parts]
    reply.native = {"provider": request.provider, "model": request.model, "items": items}
    if not length:
        reply.calls.extend(
            {
                "id": part.function_call.id or f"call-{secrets.token_hex(4)}",
                "name": part.function_call.name,
                "arguments": dict(part.function_call.args or {}),
            }
            for part in parts
            if part.function_call
        )
    return reply.cited(sources)
