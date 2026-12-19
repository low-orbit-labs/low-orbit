from ai.backends.exchange import AIError, ModelReply, ModelRequest

import base64
import json
import secrets

import ai.backends.exchange


# Asks a custom server's model, like LM Studio's, and fills reply with the answer. Such servers mostly have only Chat
# Completions, which can't search.
def ask(request: ModelRequest, reply: ModelReply):

    def build_content(message: dict) -> str | list[dict]:
        text, files = ai.backends.exchange.split(message)
        parts = []
        for file in files:
            url = f"data:{file['mime_type']};base64,{base64.b64encode(file['data']).decode()}"
            if file["mime_type"].startswith("image/"):
                parts.append({"type": "image_url", "image_url": {"url": url}})
            else:
                parts.append({"type": "file", "file": {"filename": file["name"], "file_data": url}})
        if not parts:
            return text
        return [*parts, {"type": "text", "text": text}] if text else parts

    def build_conversation() -> list[dict]:
        sent = []
        for message in request.messages:
            role = message["role"]
            asked = message.get("calls") or []
            if role == "tool":
                sent += [
                    {"role": "tool", "tool_call_id": result["id"], "content": result["content"]}
                    for result in message["results"]
                ]
            elif role == "assistant" and asked:
                requests = [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {"name": call["name"], "arguments": json.dumps(call["arguments"] or {})},
                    }
                    for call in asked
                ]
                sent.append({"role": "assistant", "content": message.get("content") or None, "tool_calls": requests})
            else:
                sent.append({"role": role, "content": build_content(message)})
        return sent

    offered = [
        {
            "type": "function",
            "function": {"name": tool["name"], "description": tool["description"], "parameters": tool["parameters"]},
        }
        for tool in request.tools
    ]
    stream = request.client.chat.completions.create(  # ty: ignore
        model=request.model,
        messages=[{"role": "system", "content": request.instructions}, *build_conversation()],
        stream=True,
        stream_options={"include_usage": True},
        **({"reasoning_effort": request.effort} if request.effort else {}),
        **({"tools": offered} if offered else {}),
    )
    # Each tool call arrives in pieces, keyed by its index. Some servers give no ids.
    coming = {}
    with stream:
        for chunk in stream:
            if request.stopped():  # ty: ignore
                break
            # The usage comes last, in a chunk of its own.
            if chunk.usage:
                request.tokens_used(chunk.usage.total_tokens)  # ty: ignore
            delta = chunk.choices[0].delta if chunk.choices else None
            if delta and delta.refusal:
                raise AIError("The request was declined.")
            if delta and delta.content:
                reply.take(delta.content)
            for piece in (delta.tool_calls or []) if delta else []:
                call = coming.setdefault(piece.index, {"id": "", "name": "", "arguments": ""})
                call["id"] = piece.id or call["id"]
                if piece.function:
                    call["name"] = piece.function.name or call["name"]
                    call["arguments"] += piece.function.arguments or ""
            if chunk.choices and chunk.choices[0].finish_reason == "length":
                reply.truncated = True
    if not reply.truncated:
        reply.calls.extend(
            {
                "id": call["id"] or f"call-{secrets.token_hex(4)}",
                "name": call["name"],
                "arguments": ai.backends.exchange.parse_arguments(call["arguments"]),
            }
            for _, call in sorted(coming.items())
        )


# Such servers don't say which models take an effort, so "default" sends none.
EFFORTS = ["default", "low", "medium", "high"]


# A server that needs no key still has to be sent one.
def make_client(key: str, url: str):
    # Imported on first use, since loading it would slow every app's start.
    import openai

    return openai.OpenAI(api_key=key or "none", base_url=url, timeout=60.0)


# Every model the server has, newest first. Some servers, like LM Studio, don't say when a model was made. No model is
# assumed to search.
def list_models(client) -> list[dict]:
    listed = sorted(client.models.list(), key=lambda model: getattr(model, "created", 0) or 0, reverse=True)
    return [
        {"id": model.id, "name": model.id, "efforts": EFFORTS, "adaptive": False, "search": False} for model in listed
    ]
