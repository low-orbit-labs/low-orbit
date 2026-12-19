from ai.backends.exchange import AIError, ModelReply, ModelRequest

import base64

import ai.backends.exchange

# The most web searches a model makes for one answer, since each costs extra.
MAX_SEARCHES = 5
# An answer's token limit while its model's own isn't known, like before the models are listed.
MAX_TOKENS = 16000
# The beta that lets a request say what happens to replayed thinking blocks that no longer fit the conversation.
THINKING_BINDING = "thinking-binding-controls-2026-08-01"


# Asks one of Anthropic's models, through its Messages API, and fills reply with the answer.
def ask(request: ModelRequest, reply: ModelReply):

    def build_content(message: dict) -> str | list[dict]:
        text, files = ai.backends.exchange.split(message)
        parts = []
        for file in files:
            data = base64.b64encode(file["data"]).decode()
            source = {"type": "base64", "media_type": file["mime_type"], "data": data}
            parts.append({"type": "image" if file["mime_type"].startswith("image/") else "document", "source": source})
        if not parts:
            return text
        return [*parts, {"type": "text", "text": text}] if text else parts

    def build_conversation() -> list[dict]:
        sent = []
        for number, message in enumerate(request.messages):
            role = message["role"]
            given = message.get("native")
            asked = message.get("calls") or []
            text = message.get("content", "")
            # Tool results are sent as a user's turn, so a user's message right after them, like one sent while the
            # tools ran, joins that turn.
            if role == "user" and number and request.messages[number - 1]["role"] == "tool":
                parts = build_content(message)
                if isinstance(parts, list):
                    sent[-1]["content"] += parts  # ty: ignore
                elif parts:
                    sent[-1]["content"].append({"type": "text", "text": parts})
            elif role == "tool":
                blocks = [
                    {
                        "type": "tool_result",
                        "tool_use_id": result["id"],
                        "content": result["content"],
                        "is_error": result.get("failed", False),
                    }
                    for result in message["results"]
                ]
                sent.append({"role": "user", "content": blocks})
            elif (
                role == "assistant"
                and given
                and (given["provider"], given["model"]) == (request.provider, request.model)
            ):
                sent.append({"role": "assistant", "content": given["items"]})
            elif role == "assistant" and asked:
                blocks = [{"type": "text", "text": text}] if text else []
                blocks += [
                    {"type": "tool_use", "id": call["id"], "name": call["name"], "input": call["arguments"] or {}}
                    for call in asked
                ]
                sent.append({"role": "assistant", "content": blocks})
            else:
                sent.append({"role": role, "content": build_content(message)})
        return sent

    def build_arguments() -> dict:
        arguments = {}
        # Anthropic caches the conversation so far, so the next question reads it again for less.
        if request.cache:
            arguments["cache_control"] = {"type": "ephemeral"}
        if request.effort:
            arguments["output_config"] = {"effort": request.effort}
        # A thinking block is bound to the instructions, tools and messages before it. Those can change between turns,
        # like when AGENTS.md is edited, the mode is switched or web search is turned on, or since a session was saved.
        # Blocks that no longer fit are dropped and the model thinks again, so the request doesn't fail.
        if request.info and request.info["adaptive"]:
            arguments["thinking"] = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
            arguments["betas"] = [THINKING_BINDING]
        offered = [
            {"name": tool["name"], "description": tool["description"], "input_schema": tool["parameters"]}
            for tool in request.tools
        ]
        if request.search_is_allowed:
            offered.append({"type": "web_search_20250305", "name": "web_search", "max_uses": MAX_SEARCHES})
        if offered:
            arguments["tools"] = offered
        return arguments

    # Streams the answer to turn, and returns its final message, or None if the request was stopped.
    def stream_answer(turn: list):
        with request.client.beta.messages.stream(  # ty: ignore
            model=request.model,
            max_tokens=(request.info or {}).get("output") or MAX_TOKENS,
            system=request.instructions,
            messages=turn,
            **arguments,
        ) as stream:
            for event in stream:
                if request.stopped():  # ty: ignore
                    return
                # A search starts once its whole query has arrived, and ends when its results begin.
                if event.type == "content_block_stop" and event.content_block.type == "server_tool_use":
                    reply.after_search = True
                    request.searched(str(event.content_block.input.get("query", "")), False)  # ty: ignore
                elif event.type == "content_block_start" and event.content_block.type == "web_search_tool_result":
                    request.searched("", True)  # ty: ignore
                elif event.type == "text":
                    reply.take(event.text)
            return stream.get_final_message()

    arguments = build_arguments()
    # The answer so far, sent back so the model can go on after it pauses partway through its searches.
    said = []
    # The cited pages as {address: title}. The model gives them apart from its text.
    sent = build_conversation()
    while True:
        turn = [*sent, {"role": "assistant", "content": said}] if said else sent
        response = stream_answer(turn)
        if response is None:
            return
        used = response.usage
        request.tokens_used(  # ty: ignore
            used.input_tokens
            + used.output_tokens
            + (used.cache_creation_input_tokens or 0)
            + (used.cache_read_input_tokens or 0)
        )
        for block in response.content:
            for citation in (block.citations or []) if block.type == "text" else []:
                if citation.type == "web_search_result_location":
                    reply.sources.setdefault(citation.url, citation.title or citation.url)
        if response.stop_reason != "pause_turn":
            break
        said += response.content
    if response.stop_reason == "refusal":
        raise AIError("The request was declined.")
    blocks = [*said, *response.content]
    items = [block.to_dict(mode="json") for block in blocks]
    reply.native = {"provider": request.provider, "model": request.model, "items": items}
    # An answer is also cut short when the conversation fills the model's context window. Its last call may be cut off.
    if response.stop_reason in ("max_tokens", "model_context_window_exceeded"):
        reply.truncated = True
    elif response.stop_reason == "tool_use":
        reply.calls.extend(
            {"id": block.id, "name": block.name, "arguments": block.input if isinstance(block.input, dict) else None}
            for block in blocks
            if block.type == "tool_use"
        )


EFFORTS = ("low", "medium", "high", "xhigh", "max")


def make_client(key: str, url: str):
    # Imported on first use, since loading it would slow every app's start.
    import anthropic

    return anthropic.Anthropic(api_key=key, timeout=60.0)


# Anthropic's models that aren't deprecated or retired, each with the capabilities it reports.
def list_models(client) -> list[dict]:
    models = []
    for info in client.models.list(limit=1000):
        if info.lifecycle in ("deprecated", "retired"):
            continue
        capabilities = info.capabilities
        effort = capabilities.effort if capabilities else None
        efforts = [
            level
            for level in EFFORTS
            if effort and effort.supported and getattr(effort, level) and getattr(effort, level).supported
        ]
        adaptive = bool(capabilities and capabilities.thinking.types.adaptive.supported)
        search = bool(capabilities and capabilities.server_tools.web_search.supported)
        models.append(
            {
                "id": info.id,
                "name": info.display_name,
                "efforts": efforts,
                "adaptive": adaptive,
                "search": search,
                "context": info.max_input_tokens,
                "output": info.max_tokens,
                "images": bool(capabilities and capabilities.image_input.supported),
                "pdfs": bool(capabilities and capabilities.pdf_input.supported),
            }
        )
    return models
