from anthropic import Anthropic
from httpx2 import MockTransport, Response
from openai import OpenAI
from ai.backends.exchange import AIError, ModelRequest
from ai.llm import LLM

import json

import google.genai
import httpx2
import pytest

import ai.backends.router

TOOLS = [
    {
        "name": "read",
        "description": "Read a file.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    }
]
QUESTION = {"role": "user", "content": "What's in a.txt?"}
CALL = {"id": "call_1", "name": "read", "arguments": {"path": "a.txt"}}
RESULT = {"role": "tool", "results": [{"id": "call_1", "name": "read", "content": "hello", "failed": False}]}
PICTURE = {
    "role": "user",
    "content": "What's this?",
    "attachments": [{"name": "a.png", "mime_type": "image/png", "data": b"png"}],
}


# A client for provider whose fake server answers each request with the events, as server-sent events, and appends
# each request's body to sent.
def make_client(provider, events, sent, named=False, done=False):
    lines = []
    for event in events:
        if named:
            lines.append(f"event: {event['type']}")
        lines += [f"data: {json.dumps(event)}", ""]
    if done:
        lines += ["data: [DONE]", ""]
    body = "\n".join(lines) + "\n"

    def handle(request):
        sent.append(json.loads(request.content))
        return Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())

    http = httpx2.Client(transport=MockTransport(handle))
    if provider == "anthropic":
        return Anthropic(api_key="key", http_client=http, max_retries=0)
    if provider == "gemini":
        return google.genai.Client(api_key="key", vertexai=False, http_options={"httpx_client": http})
    return OpenAI(api_key="key", base_url="https://example.com/v1", http_client=http, max_retries=0)


def ask(provider, client, messages, tools=TOOLS, model="m"):
    shown = []
    request = ModelRequest(
        provider,
        ai.backends.router.PROVIDER_COMPANIES[provider],
        client,
        model,
        "",
        None,
        instructions="Be brief.",
        messages=messages,
        tools=tools,
        stopped=lambda: False,
        tokens_used=lambda tokens: None,
        searched=lambda query, finished: None,
    )
    reply = ai.backends.router.answer(request, shown.append)
    return reply, "".join(shown), reply.truncated


def make_anthropic_events(stop_reason, blocks):
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "m",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    events = [{"type": "message_start", "message": message}]
    for index, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": index, "content_block": start})
        events += [{"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas]
        events.append({"type": "content_block_stop", "index": index})
    events.append(
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 2},
        }
    )
    events.append({"type": "message_stop"})
    return events


ANTHROPIC_CALL = make_anthropic_events(
    "tool_use",
    [
        ({"type": "text", "text": ""}, [{"type": "text_delta", "text": "Let me look."}]),
        (
            {"type": "tool_use", "id": "call_1", "name": "read", "input": {}},
            [{"type": "input_json_delta", "partial_json": '{"path": "a.txt"}'}],
        ),
    ],
)


def test_anthropic_calls_a_tool():
    sent = []
    reply, shown, _ = ask("anthropic", make_client("anthropic", ANTHROPIC_CALL, sent, named=True), [QUESTION])
    assert shown == reply.content == "Let me look."
    assert reply.calls == [CALL]
    assert [item["type"] for item in reply.native["items"]] == ["text", "tool_use"]
    assert reply.native["items"][1]["input"] == {"path": "a.txt"}
    assert sent[0]["tools"] == [{"name": "read", "description": "Read a file.", "input_schema": TOOLS[0]["parameters"]}]


def test_anthropic_sends_calls_and_results():
    sent = []
    messages = [QUESTION, {"role": "assistant", "content": "Let me look.", "calls": [CALL]}, RESULT]
    ask("anthropic", make_client("anthropic", ANTHROPIC_CALL, sent, named=True), messages)
    assert sent[0]["messages"] == [
        {"role": "user", "content": "What's in a.txt?"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Let me look."},
                {"type": "tool_use", "id": "call_1", "name": "read", "input": {"path": "a.txt"}},
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "call_1", "content": "hello", "is_error": False}],
        },
    ]


def test_anthropic_replays_its_own_thinking():
    items = [
        {"type": "thinking", "thinking": "Read it.", "signature": "sig"},
        {"type": "tool_use", "id": "call_1", "name": "read", "input": {"path": "a.txt"}},
    ]
    native = {"provider": "anthropic", "model": "m", "items": items}
    messages = [QUESTION, {"role": "assistant", "content": "", "calls": [CALL], "native": native}, RESULT]
    sent = []
    ask("anthropic", make_client("anthropic", ANTHROPIC_CALL, sent, named=True), messages)
    assert sent[0]["messages"][1]["content"] == items
    # Another model can't read this thinking, so it's sent only the call.
    sent = []
    ask("anthropic", make_client("anthropic", ANTHROPIC_CALL, sent, named=True), messages, model="other")
    assert [block["type"] for block in sent[0]["messages"][1]["content"]] == ["tool_use"]


def test_anthropic_without_tools_answers_as_before():
    sent = []
    events = make_anthropic_events(
        "end_turn", [({"type": "text", "text": ""}, [{"type": "text_delta", "text": "Hi."}])]
    )
    reply, _, _ = ask("anthropic", make_client("anthropic", events, sent, named=True), [QUESTION], tools=())
    assert reply.content == "Hi." and reply.calls == []
    assert "tools" not in sent[0]
    assert sent[0]["messages"] == [{"role": "user", "content": "What's in a.txt?"}]


def make_responses_events(output, status="completed"):
    response = {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "model": "m",
        "status": status,
        "output": output,
        "incomplete_details": None,
        "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
    }
    texts = [
        {
            "type": "response.output_text.delta",
            "item_id": item["id"],
            "output_index": 0,
            "content_index": 0,
            "delta": part["text"],
            "sequence_number": 1,
        }
        for item in output
        if item["type"] == "message"
        for part in item["content"]
    ]
    return [*texts, {"type": f"response.{status}", "response": response, "sequence_number": 2}]


RESPONSES_OUTPUT = [
    {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "secret"},
    {
        "type": "message",
        "id": "msg_1",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": "Let me look.", "annotations": []}],
    },
    {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "read",
        "arguments": '{"path": "a.txt"}',
        "status": "completed",
    },
]


def test_responses_calls_a_tool():
    sent = []
    reply, shown, _ = ask("openai", make_client("openai", make_responses_events(RESPONSES_OUTPUT), sent), [QUESTION])
    assert shown == reply.content == "Let me look."
    assert reply.calls == [CALL]
    assert reply.native["items"] == RESPONSES_OUTPUT
    assert sent[0]["tools"] == [
        {
            "type": "function",
            "name": "read",
            "description": "Read a file.",
            "parameters": TOOLS[0]["parameters"],
            "strict": False,
        }
    ]
    assert sent[0]["include"] == ["reasoning.encrypted_content"]


def test_responses_keeps_no_reasoning_it_cant_send_back():
    output = [{**RESPONSES_OUTPUT[0], "encrypted_content": None}, *RESPONSES_OUTPUT[1:]]
    sent = []
    reply, _, _ = ask("grok", make_client("grok", make_responses_events(output), sent), [QUESTION])
    assert [item["type"] for item in reply.native["items"]] == ["message", "function_call"]
    assert "include" not in sent[0]


def test_responses_sends_calls_and_results():
    sent = []
    messages = [QUESTION, {"role": "assistant", "content": "Let me look.", "calls": [CALL]}, RESULT]
    ask("openai", make_client("openai", make_responses_events(RESPONSES_OUTPUT), sent), messages)
    assert sent[0]["input"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "What's in a.txt?"},
        {"role": "assistant", "content": "Let me look."},
        {"type": "function_call", "call_id": "call_1", "name": "read", "arguments": '{"path": "a.txt"}'},
        {"type": "function_call_output", "call_id": "call_1", "output": "hello"},
    ]


def test_responses_sends_an_image():
    sent = []
    ask("openai", make_client("openai", make_responses_events(RESPONSES_OUTPUT), sent), [PICTURE])
    assert sent[0]["input"][1]["content"] == [
        {"type": "input_image", "image_url": "data:image/png;base64,cG5n", "detail": "auto"},
        {"type": "input_text", "text": "What's this?"},
    ]


def test_responses_replays_its_own_items():
    native = {"provider": "openai", "model": "m", "items": RESPONSES_OUTPUT}
    messages = [QUESTION, {"role": "assistant", "content": "Let me look.", "calls": [CALL], "native": native}, RESULT]
    sent = []
    ask("openai", make_client("openai", make_responses_events(RESPONSES_OUTPUT), sent), messages)
    assert sent[0]["input"][2:5] == RESPONSES_OUTPUT


def test_responses_with_broken_arguments():
    output = [{**RESPONSES_OUTPUT[2], "arguments": '{"path": '}]
    reply, _, _ = ask("openai", make_client("openai", make_responses_events(output), []), [QUESTION])
    assert reply.calls == [{"id": "call_1", "name": "read", "arguments": None}]


GEMINI_CHUNKS = [
    {"candidates": [{"content": {"role": "model", "parts": [{"text": "Let me look."}]}}]},
    {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [
                        {"functionCall": {"name": "read", "args": {"path": "a.txt"}}, "thoughtSignature": "AAE="}
                    ],
                },
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {"totalTokenCount": 5},
    },
]


def test_gemini_calls_a_tool():
    sent = []
    reply, shown, _ = ask("gemini", make_client("gemini", GEMINI_CHUNKS, sent), [QUESTION])
    assert shown == reply.content == "Let me look."
    [call] = reply.calls
    assert call.pop("id").startswith("call-")
    assert call == {"name": "read", "arguments": {"path": "a.txt"}}
    assert reply.native["items"][1]["thought_signature"] == "AAE="
    assert sent[0]["tools"] == [
        {
            "functionDeclarations": [
                {"name": "read", "description": "Read a file.", "parameters_json_schema": TOOLS[0]["parameters"]}
            ]
        }
    ]


def test_gemini_sends_calls_and_results():
    sent = []
    messages = [QUESTION, {"role": "assistant", "content": "Let me look.", "calls": [CALL]}, RESULT]
    ask("gemini", make_client("gemini", GEMINI_CHUNKS, sent), messages)
    assert sent[0]["contents"] == [
        {"role": "user", "parts": [{"text": "What's in a.txt?"}]},
        {
            "role": "model",
            "parts": [{"text": "Let me look."}, {"functionCall": {"name": "read", "args": {"path": "a.txt"}}}],
        },
        {"role": "user", "parts": [{"functionResponse": {"name": "read", "response": {"output": "hello"}}}]},
    ]


def test_gemini_replays_its_thought_signatures():
    first = []
    reply, _, _ = ask("gemini", make_client("gemini", GEMINI_CHUNKS, first), [QUESTION])
    answered = {"role": "assistant", "content": reply.content, "calls": reply.calls, "native": reply.native}
    messages = [QUESTION, answered, RESULT]
    sent = []
    ask("gemini", make_client("gemini", GEMINI_CHUNKS, sent), messages)
    assert sent[0]["contents"][1]["parts"][1]["thoughtSignature"] == "AAE="


def make_completions_events(pieces, finish_reason):
    chunk = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m"}
    chunks = [{**chunk, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in pieces]
    chunks.append({**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}]})
    chunks.append({**chunk, "choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
    return chunks


def make_completions_call(arguments):
    return [
        {"role": "assistant", "content": "Let me look."},
        {
            "tool_calls": [
                {"index": 0, "id": "call_1", "type": "function", "function": {"name": "read", "arguments": ""}}
            ]
        },
        *({"tool_calls": [{"index": 0, "function": {"arguments": piece}}]} for piece in arguments),
    ]


def test_completions_calls_a_tool():
    sent = []
    events = make_completions_events(make_completions_call(['{"path": ', '"a.txt"}']), "tool_calls")
    reply, shown, _ = ask("custom", make_client("custom", events, sent, done=True), [QUESTION])
    assert shown == reply.content == "Let me look."
    assert reply.calls == [CALL]
    assert sent[0]["tools"] == [
        {
            "type": "function",
            "function": {"name": "read", "description": "Read a file.", "parameters": TOOLS[0]["parameters"]},
        }
    ]


def test_completions_sends_calls_and_results():
    sent = []
    messages = [QUESTION, {"role": "assistant", "content": "", "calls": [CALL]}, RESULT]
    events = make_completions_events([{"content": "Done."}], "stop")
    ask("custom", make_client("custom", events, sent, done=True), messages)
    assert sent[0]["messages"][2:] == [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "read", "arguments": '{"path": "a.txt"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "hello"},
    ]


def test_completions_sends_an_image():
    sent = []
    events = make_completions_events([{"content": "Done."}], "stop")
    ask("custom", make_client("custom", events, sent, done=True), [PICTURE])
    assert sent[0]["messages"][1]["content"] == [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,cG5n"}},
        {"type": "text", "text": "What's this?"},
    ]


def test_completions_drops_a_call_cut_off():
    events = make_completions_events(make_completions_call(['{"path": ']), "length")
    reply, _, truncated = ask("custom", make_client("custom", events, [], done=True), [QUESTION])
    assert truncated and reply.calls == []


class PickedBackend:
    def __init__(self, request):
        self._request = request

    @property
    def can_search(self):
        return False

    def prepare_request(self, thinking=True):
        return self._request


def test_llm_hands_over_the_whole_reply(qtbot):
    called = make_client("anthropic", ANTHROPIC_CALL, [], named=True)
    request = ModelRequest("anthropic", "Anthropic", called, "m", "", None)
    llm = LLM(PickedBackend(request), "Be brief.")
    with qtbot.waitSignal(llm.replied) as replied:
        llm.ask([QUESTION], tools=TOOLS)
    assert replied.args[0].calls == [CALL]


@pytest.mark.parametrize("provider", ["anthropic", "openai", "gemini", "custom"])
def test_an_empty_answer_fails(provider):
    events = {
        "anthropic": make_anthropic_events("end_turn", []),
        "openai": make_responses_events([]),
        "gemini": [{"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": "STOP"}]}],
        "custom": make_completions_events([], "stop"),
    }[provider]
    with pytest.raises(AIError):
        ask(
            provider,
            make_client(provider, events, [], named=provider == "anthropic", done=provider == "custom"),
            [QUESTION],
        )
