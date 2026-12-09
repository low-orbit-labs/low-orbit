import base64
import contextlib
import functools
import html
import re
import threading

import anthropic
import google.genai
import google.genai.errors
import httpx2
import keyring
import keyring.errors
import openai
import PySide6.QtCore

import ai.llm

SERVICE = "low-orbit"
PROVIDERS = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Gemini", "grok": "Grok", "custom": "Custom"}
URLS = {"openai": "https://api.openai.com/v1", "grok": "https://api.x.ai/v1"}
ANTHROPIC_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Their APIs don't say which models take an effort, or which of Google's levels a model takes, so "default" sends none.
OTHER_EFFORTS = ["default", "low", "medium", "high"]
GEMINI_EFFORTS = ["default", "minimal", "low", "medium", "high", "xhigh"]
# Who answers for each provider, as its errors name it.
SOURCES = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Google", "grok": "xAI", "custom": "the server"}
# The most web searches an Anthropic model makes for one answer, since each costs extra. The others have no such limit.
MAX_SEARCHES = 5
# The most tokens an Anthropic answer may have while its model's own limit isn't known, as before its models are listed.
# The other APIs don't have to be given one.
MAX_TOKENS = 16000


def _call(provider, function):
    source = SOURCES[provider]
    starting = source[:1].upper() + source[1:]
    try:
        return function()
    except anthropic.AuthenticationError, openai.AuthenticationError:
        raise ai.llm.AIError(f"{starting} rejected the API key.") from None
    except anthropic.RateLimitError, openai.RateLimitError:
        raise ai.llm.AIError(f"{starting}'s rate limit was reached. Try again shortly.") from None
    except (anthropic.APIStatusError, openai.APIStatusError) as error:
        # An error partway through a streamed answer comes with the answer's status, 200.
        status = f" ({error.status_code})" if error.status_code != 200 else ""
        raise ai.llm.AIError(f"{starting} returned an error{status}: {error.message}") from None
    except anthropic.APIConnectionError, openai.APIConnectionError:
        raise ai.llm.AIError(f"Couldn't reach {source}. Check the internet connection.") from None
    # OpenAI's errors partway through a streamed answer have no status at all.
    except (anthropic.APIError, openai.APIError) as error:
        raise ai.llm.AIError(f"{starting} returned an error: {error.message}") from None
    # Google says a key is wrong with a 400, as it does any request it can't take, so its message has to say so.
    except google.genai.errors.APIError as error:
        if error.code == 429:
            raise ai.llm.AIError(f"{starting}'s rate limit was reached. Try again shortly.") from None
        raise ai.llm.AIError(f"{starting} returned an error ({error.code}): {error.message or error.status}") from None
    # Google's library lets its connection's own errors through.
    except httpx2.TransportError:
        raise ai.llm.AIError(f"Couldn't reach {source}. Check the internet connection.") from None


def list_models(provider, client):
    def anthropic_models():
        models = []
        for info in client.models.list(limit=1000):
            if info.lifecycle in ("deprecated", "retired"):
                continue
            capabilities = info.capabilities
            effort = capabilities.effort if capabilities else None
            efforts = [
                level
                for level in ANTHROPIC_EFFORTS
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

    def other_models():
        # OpenAI and xAI list every model, including those for images, speech and embeddings, and dated copies.
        unusable = re.compile(
            r"audio|realtime|tts|transcribe|whisper|image|dall-e|sora|embed|moderation|search|computer-use|"
            r"codex|instruct|davinci|babbage|-pro\b|-\d{4}-\d{2}-\d{2}$"
        )
        # Some servers, like LM Studio, don't say when a model was made.
        listed = sorted(client.models.list(), key=lambda model: getattr(model, "created", 0) or 0, reverse=True)
        # They don't say which models can search; one that can't fails when it's asked to.
        search = provider != "custom"
        return [
            {"id": model.id, "name": model.id, "efforts": OTHER_EFFORTS, "adaptive": False, "search": search}
            for model in listed
            if provider == "custom" or not unusable.search(model.id)
        ]

    def gemini_models():
        # Google lists models for images, speech, music, video and embeddings too, and pinned copies of others. Gemma's
        # take no instructions, which every question is sent.
        unusable = re.compile(r"image|veo|lyria|tts|audio|live|embed|aqa|robotics|computer-use|gemma|-\d{3}$")
        # Google doesn't say when a model was made, so the newest are found by their version, like the 3.1 in
        # gemini-3.1-pro.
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
            # Gemini 2.5 and older are given a budget of tokens to think with, not a level, so they're sent none.
            levels = info.thinking and not re.match(r"gemini-[12]\.", model)
            models.append(
                {
                    "id": model,
                    "name": info.display_name or model,
                    "efforts": GEMINI_EFFORTS if levels else [],
                    "adaptive": False,
                    "search": True,
                    "context": info.input_token_limit,
                }
            )
        return models

    listing = {"anthropic": anthropic_models, "gemini": gemini_models}.get(provider, other_models)
    return _call(provider, listing)


# Messages are a conversation's turns so far, as {"role": "user" or "assistant", "content": text}, ending with the user's.
# A user's can have attachments too, each as {name, type, data}, its MIME type and its data, as attachments.py prepares
# it. With cache, Anthropic keeps the conversation so far for the next question to read again for less.
# The answer streams in, each piece given to show as it comes. Once stopped() is true, it ends with what came by then.
# With search, the model may search the web first: each search calls searched(query, False) as it starts and
# searched(query, True) once its results come, with its query if that's known by then, or else "". OpenAI's and xAI's
# models link the pages they draw on in their text; Anthropic's and Google's cite them apart from it, so those are listed
# at the end. An answer that stops at its length limit calls truncated() before it ends.
def answer(
    provider,
    client,
    model,
    effort,
    info,
    instructions,
    messages,
    search,
    show,
    stopped,
    spend,
    searched,
    truncated,
    cache=False,
):
    pieces = []
    # Text that comes after a search starts a paragraph of its own.
    after_search = False

    def take(text):
        nonlocal after_search
        if after_search and pieces:
            text = "\n\n" + text
        after_search = False
        pieces.append(text)
        show(text)

    # The answer, with the pages it cites listed at the end, from their titles by their addresses.
    def cited(sources):
        if not sources:
            return "".join(pieces)
        links = []
        for url, title in sources.items():
            # Escaped, so the brackets and asterisks in it show as they are.
            title = re.sub(r"([\\`*_\[\]<>])", r"\\\1", title)
            links.append(f"- [{title}](<{url}>)")
        return "".join(pieces).rstrip() + "\n\n**Sources**\n\n" + "\n".join(links)

    # A message's content as the API of style takes it. Text files go in its text, each in a tag with its name; images
    # and PDFs are parts of their own, before it.
    def content(message, style):
        files = message.get("attachments") or []
        texts = [
            f'<file name="{html.escape(file["name"])}">\n{file["data"].decode()}\n</file>'
            for file in files
            if file["type"] == "text/plain"
        ]
        text = "\n\n".join([*texts, message["content"]]).strip() if texts else message["content"]
        parts = []
        for file in files:
            kind = file["type"]
            if kind == "text/plain":
                continue
            image = kind.startswith("image/")
            data = base64.b64encode(file["data"]).decode()
            url = f"data:{kind};base64,{data}"
            if style == "anthropic":
                source = {"type": "base64", "media_type": kind, "data": data}
                part = {"type": "image", "source": source} if image else {"type": "document", "source": source}
            elif style == "responses":
                part = (
                    {"type": "input_image", "image_url": url, "detail": "auto"}
                    if image
                    else {"type": "input_file", "filename": file["name"], "file_data": url}
                )
            elif style == "gemini":
                part = {"inline_data": {"mime_type": kind, "data": file["data"]}}
            else:
                part = (
                    {"type": "image_url", "image_url": {"url": url}}
                    if image
                    else {"type": "file", "file": {"filename": file["name"], "file_data": url}}
                )
            parts.append(part)
        if style == "gemini":
            return [*parts, {"text": text}] if text else parts
        if not parts:
            return text
        return [*parts, {"type": "input_text" if style == "responses" else "text", "text": text}] if text else parts

    def ask_anthropic():
        nonlocal after_search
        arguments = {}
        if cache:
            arguments["cache_control"] = {"type": "ephemeral"}
        if effort:
            arguments["output_config"] = {"effort": effort}
        if info and info["adaptive"]:
            arguments["thinking"] = {"type": "adaptive"}
        if search:
            arguments["tools"] = [{"type": "web_search_20250305", "name": "web_search", "max_uses": MAX_SEARCHES}]
        # What the answer has said so far, sent back for it to go on when it pauses partway through its searches.
        said = []
        # The titles of the pages it cites, by their addresses.
        sources = {}
        sent = [{"role": message["role"], "content": content(message, "anthropic")} for message in messages]
        while True:
            turn = [*sent, {"role": "assistant", "content": said}] if said else sent
            with client.messages.stream(
                model=model,
                max_tokens=(info or {}).get("output") or MAX_TOKENS,
                system=instructions,
                messages=turn,
                **arguments,
            ) as stream:
                for event in stream:
                    if stopped():
                        return "".join(pieces)
                    # A search starts once its query has come, and ends as its results do.
                    if event.type == "content_block_stop" and event.content_block.type == "server_tool_use":
                        after_search = True
                        searched(str(event.content_block.input.get("query", "")), False)
                    elif event.type == "content_block_start" and event.content_block.type == "web_search_tool_result":
                        searched("", True)
                    elif event.type == "text":
                        take(event.text)
                response = stream.get_final_message()
            used = response.usage
            spend(
                used.input_tokens
                + used.output_tokens
                + (used.cache_creation_input_tokens or 0)
                + (used.cache_read_input_tokens or 0)
            )
            for block in response.content:
                for citation in (block.citations or []) if block.type == "text" else []:
                    if citation.type == "web_search_result_location":
                        sources.setdefault(citation.url, citation.title or citation.url)
            if response.stop_reason != "pause_turn":
                break
            said += response.content
        if response.stop_reason == "refusal":
            raise ai.llm.AIError("The request was declined.")
        # Or it stops once the conversation fills the model's context window.
        if response.stop_reason in ("max_tokens", "model_context_window_exceeded"):
            truncated()
        return cited(sources)

    def ask_responses():
        nonlocal after_search
        arguments = {}
        if effort:
            arguments["reasoning"] = {"effort": effort}
        if search:
            arguments["tools"] = [{"type": "web_search"}]
        stream = client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": instructions},
                *({"role": message["role"], "content": content(message, "responses")} for message in messages),
            ],
            stream=True,
            # It's sent the whole chat each time, so it needn't keep the answer.
            store=False,
            **arguments,
        )
        with stream:
            for event in stream:
                if stopped():
                    break
                if event.type == "response.output_text.delta":
                    take(event.delta)
                # A search's query comes only once it's done. One that opens a page has none.
                elif event.type == "response.output_item.added" and event.item.type == "web_search_call":
                    after_search = True
                    searched("", False)
                elif event.type == "response.output_item.done" and event.item.type == "web_search_call":
                    action = getattr(event.item, "action", None)
                    queries = getattr(action, "queries", None) or [""]
                    searched(getattr(action, "query", None) or queries[0], True)
                elif event.type == "response.refusal.delta":
                    raise ai.llm.AIError("The request was declined.")
                elif event.type == "response.failed":
                    problem = event.response.error.message if event.response.error else "the answer failed"
                    raise ai.llm.AIError(f"{SOURCES[provider]} returned an error: {problem}")
                elif event.type in ("response.completed", "response.incomplete"):
                    if event.response.usage:
                        spend(event.response.usage.total_tokens)
                    details = event.response.incomplete_details
                    if details and details.reason == "max_output_tokens":
                        truncated()
        return "".join(pieces)

    def ask_gemini():
        config = {"system_instruction": instructions}
        if effort:
            config["thinking_config"] = {"thinking_level": effort}
        if search:
            config["tools"] = [{"google_search": {}}]
        contents = [
            {"role": "model" if message["role"] == "assistant" else "user", "parts": content(message, "gemini")}
            for message in messages
        ]
        queries = []
        sources = {}
        usage = None
        stream = client.models.generate_content_stream(model=model, contents=contents, config=config)
        with contextlib.closing(stream):
            for chunk in stream:
                if stopped():
                    break
                if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                    raise ai.llm.AIError("The request was declined.")
                # Each piece says how many tokens the answer has used so far.
                usage = chunk.usage_metadata or usage
                candidate = chunk.candidates[0] if chunk.candidates else None
                if candidate is None:
                    continue
                # Its searches are made before it writes, but they're only told of as it goes on, or once it's done,
                # so they show where it has got to by then, and start no paragraph.
                grounding = candidate.grounding_metadata
                for query in (grounding.web_search_queries or []) if grounding else []:
                    if query not in queries:
                        queries.append(query)
                        searched(query, False)
                        searched(query, True)
                for source in (grounding.grounding_chunks or []) if grounding else []:
                    if source.web and source.web.uri:
                        sources.setdefault(source.web.uri, source.web.title or source.web.uri)
                for part in (candidate.content.parts or []) if candidate.content else []:
                    if part.text and not part.thought:
                        take(part.text)
                if candidate.finish_reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"):
                    raise ai.llm.AIError("The request was declined.")
                if candidate.finish_reason == "MAX_TOKENS":
                    truncated()
        if usage and usage.total_token_count:
            spend(usage.total_token_count)
        return cited(sources)

    # Custom servers, like LM Studio, mostly have only Chat Completions, which can't search.
    def ask_completions():
        stream = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": instructions},
                *({"role": message["role"], "content": content(message, "completions")} for message in messages),
            ],
            stream=True,
            stream_options={"include_usage": True},
            **({"reasoning_effort": effort} if effort else {}),
        )
        with stream:
            for chunk in stream:
                if stopped():
                    break
                # The usage comes last, in a chunk of its own.
                if chunk.usage:
                    spend(chunk.usage.total_tokens)
                delta = chunk.choices[0].delta if chunk.choices else None
                if delta and delta.refusal:
                    raise ai.llm.AIError("The request was declined.")
                if delta and delta.content:
                    take(delta.content)
                if chunk.choices and chunk.choices[0].finish_reason == "length":
                    truncated()
        return "".join(pieces)

    # Only Anthropic's models say what they can read.
    kinds = {file["type"] for message in messages for file in message.get("attachments") or []}
    if info and not info.get("images", True) and any(kind.startswith("image/") for kind in kinds):
        raise ai.llm.AIError("The model picked can't read images. Pick another from the model in the status bar.")
    if info and not info.get("pdfs", True) and "application/pdf" in kinds:
        raise ai.llm.AIError("The model picked can't read PDFs. Pick another from the model in the status bar.")
    ask = {"anthropic": ask_anthropic, "gemini": ask_gemini, "custom": ask_completions}.get(provider, ask_responses)
    text = _call(provider, ask).strip()
    if not text:
        raise ai.llm.AIError("The answer was empty.")
    return text


class Providers(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    _listed = PySide6.QtCore.Signal(str, object, object, str)

    # Each app, like the terminal, has its own default model, kept under its name. One with an assistant, like the
    # chat, has a default for that too, and talks at length, so its main model is a stronger one to start with.
    def __init__(self, settings, app, assistant=False, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._search_key = f"ai.{app}.search"
        self._compact_key = f"ai.{app}.auto_compact"
        self._keys = {}
        self._problems = {}
        self._clients = {}
        self._models = {}
        self._listing = set()
        self._listed.connect(self._take_models)
        for provider in PROVIDERS:
            try:
                self._keys[provider] = keyring.get_password(SERVICE, provider) or ""
            except keyring.errors.KeyringError as error:
                self._keys[provider] = ""
                self._problems[provider] = f"Couldn't read the system keyring: {error}"
        # Keys were once kept in the settings file.
        legacy = settings.get("anthropic_api_key")
        if legacy and not self._keys["anthropic"] and self._store("anthropic", legacy):
            settings.set("anthropic_api_key", None)
        # The terminal's choices were once the only ones, kept under ai itself.
        for name in ("provider", "model", "effort"):
            if (legacy := settings.get(f"ai.{name}")) is not None:
                settings.set(f"ai.terminal.{name}", legacy)
                settings.set(f"ai.{name}", None)
        main = ("claude-sonnet-5-5", "medium") if assistant else ("claude-haiku-5-5", "low")
        self._main = Choice(self, f"ai.{app}", main, parent=self)
        self._assistant = (
            Choice(self, f"ai.{app}.assistant", ("claude-haiku-5-5", "low"), parent=self) if assistant else None
        )
        self.refresh()

    @PySide6.QtCore.Property(list, constant=True)
    def catalog(self):
        return [{"id": provider, "name": name} for provider, name in PROVIDERS.items()]

    @PySide6.QtCore.Property(dict, notify=changed)
    def saved(self):
        return {provider: bool(key) for provider, key in self._keys.items()}

    @PySide6.QtCore.Property(dict, notify=changed)
    def problems(self):
        return self._problems

    # Each provider that's set up, as {id, name, problem, loading, models}: its problem, or "" if it has none, and
    # whether its models are still being listed, then its models, each {id, name}.
    @PySide6.QtCore.Property(list, notify=changed)
    def listing(self):
        return [
            {
                "id": provider,
                "name": name,
                "problem": self._problems.get(provider, ""),
                "loading": provider not in self._models,
                "models": [{"id": entry["id"], "name": entry["name"]} for entry in self._models.get(provider, [])],
            }
            for provider, name in PROVIDERS.items()
            if self._configured(provider)
        ]

    @PySide6.QtCore.Property(str, notify=changed)
    def url(self):
        return self._settings.get("ai.custom_url", "")

    # The app's default model, which new tabs start with.
    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def main(self):
        return self._main

    # The default model of the app's assistant, which does work like naming chats, or None for an app without one.
    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def assistant(self):
        return self._assistant

    # Whether new tabs search the web, as they do until it's turned off; /search turns it on or off in each.
    @PySide6.QtCore.Property(bool, notify=changed)
    def search(self):
        return self._settings.get(self._search_key, True) is True

    @PySide6.QtCore.Slot(bool)
    def set_search(self, search):
        self._settings.set(self._search_key, search)
        self.changed.emit()

    # Whether the assistant compacts a chat by itself as it grows long; on unless it's turned off.
    @PySide6.QtCore.Property(bool, notify=changed)
    def auto_compact(self):
        return self._settings.get(self._compact_key) is not False

    @PySide6.QtCore.Slot(bool)
    def set_auto_compact(self, on):
        self._settings.set(self._compact_key, on)
        self.changed.emit()

    @PySide6.QtCore.Slot(str, str)
    def set_key(self, provider, key):
        if self._store(provider, key.strip()):
            self._adopt(provider)

    @PySide6.QtCore.Slot(str)
    def set_url(self, url):
        url = url.strip()
        if url != self.url:
            self._settings.set("ai.custom_url", url or None)
            self._forget("custom")
            self._adopt("custom")

    @PySide6.QtCore.Slot()
    def refresh(self):
        def work(provider, client):
            try:
                self._listed.emit(provider, client, list_models(provider, client), "")
            except ai.llm.AIError as error:
                self._listed.emit(provider, client, None, str(error))

        for provider in PROVIDERS:
            if self._configured(provider) and provider not in self._models and provider not in self._listing:
                self._listing.add(provider)
                self._problems.pop(provider, None)
                threading.Thread(target=work, args=(provider, self._client(provider)), daemon=True).start()
        self.changed.emit()

    # A tab's own model, or its own assistant's, which follows the app's default until one is picked in the tab.
    def tab_choice(self, parent, assistant=False):
        return Choice(self, base=self._assistant if assistant else self._main, parent=parent)

    def _configured(self, provider):
        return bool(self.url if provider == "custom" else self._keys[provider])

    def _client(self, provider):
        if provider not in self._clients:
            key = self._keys[provider]
            if provider == "anthropic":
                self._clients[provider] = anthropic.Anthropic(api_key=key, timeout=60.0)
            elif provider == "gemini":
                # Its timeout is in milliseconds.
                self._clients[provider] = google.genai.Client(
                    api_key=key, vertexai=False, http_options={"timeout": 60_000}
                )
            else:
                url = self.url if provider == "custom" else URLS[provider]
                # A server that needs no key still has to be sent one.
                self._clients[provider] = openai.OpenAI(api_key=key or "none", base_url=url, timeout=60.0)
        return self._clients[provider]

    def _store(self, provider, key):
        try:
            if key:
                keyring.set_password(SERVICE, provider, key)
            elif keyring.get_password(SERVICE, provider) is not None:
                keyring.delete_password(SERVICE, provider)
        except keyring.errors.KeyringError as error:
            self._problems[provider] = f"Couldn't save to the system keyring: {error}"
            self.changed.emit()
            return False
        self._keys[provider] = key
        self._forget(provider)
        return True

    def _forget(self, provider):
        self._clients.pop(provider, None)
        self._models.pop(provider, None)
        self._problems.pop(provider, None)
        self._listing.discard(provider)

    # A provider just set up is used by the defaults, in place of one that isn't.
    def _adopt(self, provider):
        for choice in (self._main, self._assistant):
            if choice is not None and self._configured(provider) and not self._configured(choice.provider):
                choice.write(provider=provider, model=None)
        self.refresh()

    def _take_models(self, provider, client, models, problem):
        if self._clients.get(provider) is not client:
            return
        self._listing.discard(provider)
        if models is None:
            self._problems[provider] = problem
        else:
            self._models[provider] = models
        self.changed.emit()


# A pick of a model, from those of every provider that's set up, and how much effort it puts in. An app's default is kept
# in the settings under key, falling back to a model and effort of Anthropic's. A tab's follows a default, its base,
# until one is picked in the tab.
class Choice(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, providers, key="", fallback=None, base=None, parent=None):
        super().__init__(parent)
        self._providers = providers
        self._key = key
        self._fallback = base._fallback if base is not None else fallback
        self._base = base
        # What was picked in the tab, if it has a base.
        self._picked = {}
        providers.changed.connect(self.changed)
        if base is not None:
            base.changed.connect(self.changed)

    @PySide6.QtCore.Property(str, notify=changed)
    def provider(self):
        provider = self._read("provider")
        return provider if provider in PROVIDERS else "anthropic"

    @PySide6.QtCore.Property(str, notify=changed)
    def model(self):
        model = self._read("model")
        if model:
            return model
        if self.provider == "anthropic":
            return self._fallback[0]
        listed = self._providers._models.get(self.provider)
        return listed[0]["id"] if listed else ""

    @PySide6.QtCore.Property(str, notify=changed)
    def effort(self):
        return self._read("effort") or self._fallback[1]

    @PySide6.QtCore.Property(list, notify=changed)
    def efforts(self):
        info = self._info()
        return info["efforts"] if info else []

    # The model and the effort it's sent, as the status bar words them.
    @PySide6.QtCore.Property(str, notify=changed)
    def summary(self):
        effort = self.effort_used()
        return f"{self.model} · {effort}" if effort else self.model

    @PySide6.QtCore.Slot(str, str)
    def choose(self, provider, model):
        self.write(provider=provider, model=model)

    @PySide6.QtCore.Slot(str)
    def set_effort(self, effort):
        self.write(effort=effort)

    # What was picked in the tab, to save with it, as a chat does, and to pick again once it's opened.
    @property
    def picked(self):
        return dict(self._picked)

    def restore(self, picked):
        self._picked = {name: value for name, value in picked.items() if name in ("provider", "model", "effort")}
        self.changed.emit()

    # Picks, with None for what falls back.
    def write(self, **values):
        for name, value in values.items():
            if self._base is None:
                self._providers._settings.set(f"{self._key}.{name}", value)
            elif value is None:
                self._picked.pop(name, None)
            else:
                self._picked[name] = value
        self.changed.emit()

    def effort_used(self):
        effort = self.effort
        info = self._info()
        if effort == "default" or (info is not None and effort not in info["efforts"]):
            return ""
        return effort

    # Whether the model can search the web: not a custom server's, nor an Anthropic one that says it can't.
    def can_search(self):
        info = self._info()
        return self.provider != "custom" and (info is None or info["search"])

    # How many tokens the model takes in, if its provider says.
    def context(self):
        info = self._info()
        return info.get("context") if info else None

    def prepare(self):
        providers = self._providers
        provider = self.provider
        if not providers._configured(provider):
            missing = "server address" if provider == "custom" else f"{PROVIDERS[provider]} API key"
            raise ai.llm.AIError(f"No {missing} was given. Add one under AI, in the gear menu.")
        if not self.model:
            raise ai.llm.AIError("No model is picked. Pick one from the model in the status bar.")
        client = providers._client(provider)
        return functools.partial(answer, provider, client, self.model, self.effort_used(), self._info())

    def _read(self, name):
        if self._base is not None:
            return self._picked.get(name) or self._base._read(name)
        return self._providers._settings.get(f"{self._key}.{name}")

    def _info(self):
        return next(
            (entry for entry in self._providers._models.get(self.provider, []) if entry["id"] == self.model), None
        )
