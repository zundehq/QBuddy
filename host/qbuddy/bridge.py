"""QBuddy's model bridge: cards written by OpenAI's models, and by open-weights models, through zunde's model door.

zunde's model door speaks Anthropic's Messages API alone, and zunde is not
changed (decision 0006). Its model provider file has a form for "something
that stands in for the provider": a name, a port of this machine reached over
TLS, and the roots its certificate must lead back to. The bridge is that
stand-in. It takes the door's calls, `POST /v1/messages`, and makes each one
call of OpenAI's: of its Responses API, `POST {upstream}/responses`, on
OpenAI's own service, whose newer reasoning models take tools there alone;
of its Chat Completions API, `POST {upstream}/chat/completions`, on a server
that speaks it, as Ollama, vLLM and llama.cpp do for open-weights models.
OpenAI is asked to keep nothing of a call (`store: false`). It turns the reply back into
Anthropic's form, streamed or whole, with the tokens the provider counted,
so that zunde counts each call against its session's caps as it would a call
to Anthropic (decision 0023).

What it keeps: nothing. The key comes from zunde's vault with each call, as
the door sends it (X-Api-Key), and goes on as `Authorization: Bearer` to the
one upstream the bridge was started with; it is never written, logged or
kept. The bridge's own certificate is made for each watch, under a root
whose private key is thrown away as soon as the certificate is signed, and
the certificate's own key is deleted from the disk once the bridge has read
it. So only this bridge can be taken by the door for the provider.

Its connections, both ways, are TLS 1.3 with the post-quantum key exchange
X25519MLKEM768 alone, as zunde's door insists on for its own: a provider that
cannot agree on it is sent nothing. Python 3.14 cannot choose the key
exchange itself, so the bridge runs as a process of its own with an OpenSSL
configuration that offers that one alone (OPENSSL_CONF). An upstream on this
machine (127.0.0.1, ::1 or localhost) may be reached over plain HTTP, for a
model served on it; any other must be https.

    python3 -I bridge.py serve   reads its settings as one JSON line on standard input, prints its port, and serves
                                 until standard input is closed
    python3 -I bridge.py check   reads the settings, then a key, on standard input; prints whether the upstream takes
                                 the key, by reading its list of models, which costs nothing

Only Python's standard library, and nothing of QBuddy's: it runs from this
file alone.
"""

import http.server
import ipaddress
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

# The name the bridge's certificate is made out to, and that zunde's provider file names: never looked up.
NAME = "model-bridge.qbuddy.internal"
# The one key exchange offered, either way.
GROUP = "X25519MLKEM768"
OPENSSL_CONF = f"""openssl_conf = openssl_init
[openssl_init]
ssl_conf = ssl_sect
[ssl_sect]
system_default = system_default_sect
[system_default_sect]
Groups = {GROUP}
MinProtocol = TLSv1.3
"""
FLAVOURS = ("openai", "compatible")  # OpenAI's own service, or a server that speaks its Chat Completions API
# How long the upstream may take to answer one call: less than the 600 s zunde's door waits on a silent provider.
UPSTREAM_WAIT_S = 540
# How long the door may take to send a call, or to take the reply.
DOOR_WAIT_S = 60
LARGEST_CALL = 32 * 1024 * 1024
LARGEST_REPLY = 16 * 1024 * 1024
LARGEST_ERROR = 64 * 1024
USER_AGENT = "qbuddy-bridge/0.1"
# What stands where a provider echoed the key: no sandbox holds a model key, by zunde's design, and the bridge keeps it
# so when a provider says the key back.
WITHHELD = "<the key, withheld by QBuddy's model bridge>"
TOOL_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# An upstream's error, by its status, as Anthropic's API names it.
ERROR_KINDS = {400: "invalid_request_error", 401: "authentication_error", 403: "permission_error",
               404: "not_found_error", 413: "request_too_large", 429: "rate_limit_error"}
# How a reply ended, in OpenAI's words and then in Anthropic's.
STOPS = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use", "function_call": "tool_use",
         "content_filter": "refusal"}


class Refused(Exception):
    """A call the bridge cannot pass on, or an upstream's answer it cannot pass back: (status, kind, message)."""

    def __init__(self, status, kind, message):
        super().__init__(message)
        self.status, self.kind, self.message = status, kind, message


# ------------------------------------------------------------- the translation


def to_openai(call, flavour):
    """One call of Anthropic's Messages API, as the door sends it on, as a call of OpenAI's Chat Completions API.

    Left out, as nothing the other API has: `thinking`, `metadata` (it could
    name the developer), `context_management`, `top_k`, `cache_control` and
    the effort under `output_config`. Refused: content that is not text, an
    image, a tool's use or its result."""
    if not isinstance(call, dict):
        raise Refused(400, "invalid_request_error", "the call is not a JSON object")
    model, most = call.get("model"), call.get("max_tokens")
    if not isinstance(model, str) or not model:
        raise Refused(400, "invalid_request_error", "the call names no model")
    messages = []
    system = call.get("system")
    if system:
        messages.append({"role": "system", "content": _text(system, "the system prompt")})
    for message in call.get("messages") or []:
        messages.extend(_message(message))
    request = {"model": model, "messages": messages, "stream": False}
    if isinstance(most, int):
        # OpenAI's newer models take max_completion_tokens alone; servers that speak its API take max_tokens.
        request["max_completion_tokens" if flavour == "openai" else "max_tokens"] = most
    for name in ("temperature", "top_p"):
        if call.get(name) is not None:
            request[name] = call[name]
    if call.get("stop_sequences"):
        request["stop"] = call["stop_sequences"]
    tools = call.get("tools") or []
    if tools:
        request["tools"] = [_tool(tool) for tool in tools]
        choice = call.get("tool_choice") or {}
        kind = choice.get("type")
        if kind == "any":
            request["tool_choice"] = "required"
        elif kind == "tool":
            request["tool_choice"] = {"type": "function", "function": {"name": choice.get("name")}}
        elif kind in ("auto", "none"):
            request["tool_choice"] = kind
        if choice.get("disable_parallel_tool_use"):
            request["parallel_tool_calls"] = False
    shape = (call.get("output_config") or {}).get("format")
    if isinstance(shape, dict) and shape.get("type") == "json_schema":
        request["response_format"] = {"type": "json_schema",
                                      "json_schema": {"name": "reply", "schema": shape.get("schema") or {}}}
    return request


def _blocks(content):
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list) and all(isinstance(block, dict) for block in content):
        return content
    raise Refused(400, "invalid_request_error", "a message's content is neither text nor a list of blocks")


def _text(content, what):
    """The text of CONTENT, which must be text alone."""
    parts = []
    for block in _blocks(content):
        if block.get("type") != "text":
            raise Refused(400, "invalid_request_error",
                          f"the bridge passes on only text in {what}, not {block.get('type')!r}")
        parts.append(str(block.get("text") or ""))
    return "\n\n".join(parts)


def _message(message):
    role, blocks = message.get("role"), _blocks(message.get("content"))
    if role == "system":
        # The operator's word in the middle of the conversation, as Anthropic's newer models take it; OpenAI's API
        # takes a system message anywhere.
        return [{"role": "system", "content": _text(blocks, "a system message")}]
    if role == "assistant":
        text, calls = [], []
        for block in blocks:
            kind = block.get("type")
            if kind == "text":
                text.append(str(block.get("text") or ""))
            elif kind == "tool_use":
                calls.append({"id": block.get("id"), "type": "function",
                              "function": {"name": block.get("name"),
                                           "arguments": json.dumps(block.get("input") or {})}})
            elif kind in ("thinking", "redacted_thinking"):
                continue  # another model's reasoning, which no other provider can read
            else:
                raise Refused(400, "invalid_request_error",
                              f"the bridge cannot pass on a block of the kind {kind!r} in the model's turn")
        said = {"role": "assistant", "content": "".join(text)}
        if calls:
            said["tool_calls"] = calls
        return [said]
    if role != "user":
        raise Refused(400, "invalid_request_error", f"a message's role is {role!r}")
    # A tool's result answers the model's call, so it comes first, as a message of its own; then what was said.
    results, parts = [], []
    for block in blocks:
        kind = block.get("type")
        if kind == "tool_result":
            content = block.get("content")
            text = _text(content, "a tool's result") if content is not None else ""
            if block.get("is_error"):
                text = "The tool failed: " + text
            results.append({"role": "tool", "tool_call_id": block.get("tool_use_id"), "content": text})
        elif kind == "text":
            parts.append({"type": "text", "text": str(block.get("text") or "")})
        elif kind == "image":
            source = block.get("source") or {}
            if source.get("type") != "base64":
                raise Refused(400, "invalid_request_error", "the bridge passes on an image only as base64")
            parts.append({"type": "image_url",
                          "image_url": {"url": f"data:{source.get('media_type')};base64,{source.get('data')}"}})
        else:
            raise Refused(400, "invalid_request_error", f"the bridge cannot pass on a block of the kind {kind!r}")
    said = []
    if parts:
        plain = all(part["type"] == "text" for part in parts)
        said.append({"role": "user", "content": "\n\n".join(p["text"] for p in parts) if plain else parts})
    return results + said


def _tool(tool):
    if tool.get("type") not in (None, "custom"):
        raise Refused(400, "invalid_request_error", "the bridge passes on only tools the caller runs itself")
    function = {"name": tool.get("name"), "parameters": tool.get("input_schema") or {"type": "object"}}
    if tool.get("description"):
        function["description"] = tool["description"]
    return {"type": "function", "function": function}


def _arguments(given):
    """A tool call's arguments, as an object. Some servers give them as an object, not as text. Arguments that are no
    JSON object are passed on as the model wrote them: the tool's schema refuses them, and the model is told so."""
    if isinstance(given, dict):
        return given
    try:
        arguments = json.loads(given or "{}")
    except ValueError:
        arguments = None
    return arguments if isinstance(arguments, dict) else {"arguments_as_written": str(given)[:20000]}


def _tool_id(known):
    """A tool call's id as Anthropic's API takes it: the provider's own, or one made for it."""
    return known if isinstance(known, str) and TOOL_ID.match(known) else "toolu_bridge_" + secrets.token_hex(12)


def to_responses(call):
    """One call of Anthropic's Messages API as one of OpenAI's Responses API, for OpenAI's own service.

    `store` is false, so OpenAI keeps nothing of the call to be read again.
    Left out, as for the Chat Completions API: thinking, `metadata`,
    context management, `top_k`, the effort and the cache's marks. Left out
    as well: the temperature and `top_p`, which reasoning models refuse, and
    the stop sequences, which this API has no place for."""
    if not isinstance(call, dict):
        raise Refused(400, "invalid_request_error", "the call is not a JSON object")
    model, most = call.get("model"), call.get("max_tokens")
    if not isinstance(model, str) or not model:
        raise Refused(400, "invalid_request_error", "the call names no model")
    request = {"model": model, "input": [], "store": False, "stream": False}
    if call.get("system"):
        request["instructions"] = _text(call["system"], "the system prompt")
    for message in call.get("messages") or []:
        request["input"].extend(_item(message))
    if isinstance(most, int):
        request["max_output_tokens"] = most
    tools = call.get("tools") or []
    if tools:
        request["tools"] = [dict(_tool(tool)["function"], type="function", strict=False) for tool in tools]
        choice = call.get("tool_choice") or {}
        kind = choice.get("type")
        if kind == "any":
            request["tool_choice"] = "required"
        elif kind == "tool":
            request["tool_choice"] = {"type": "function", "name": choice.get("name")}
        elif kind in ("auto", "none"):
            request["tool_choice"] = kind
        if choice.get("disable_parallel_tool_use"):
            request["parallel_tool_calls"] = False
    shape = (call.get("output_config") or {}).get("format")
    if isinstance(shape, dict) and shape.get("type") == "json_schema":
        request["text"] = {"format": {"type": "json_schema", "name": "reply", "schema": shape.get("schema") or {}}}
    return request


def _item(message):
    """One of Anthropic's messages as the items of the Responses API's input."""
    role, blocks = message.get("role"), _blocks(message.get("content"))
    if role == "system":
        return [{"role": "developer", "content": _text(blocks, "a system message")}]
    if role == "assistant":
        text, calls = [], []
        for block in blocks:
            kind = block.get("type")
            if kind == "text":
                text.append(str(block.get("text") or ""))
            elif kind == "tool_use":
                calls.append({"type": "function_call", "call_id": block.get("id"), "name": block.get("name"),
                              "arguments": json.dumps(block.get("input") or {})})
            elif kind in ("thinking", "redacted_thinking"):
                continue
            else:
                raise Refused(400, "invalid_request_error",
                              f"the bridge cannot pass on a block of the kind {kind!r} in the model's turn")
        said = "".join(text)
        return ([{"role": "assistant", "content": said}] if said else []) + calls
    if role != "user":
        raise Refused(400, "invalid_request_error", f"a message's role is {role!r}")
    results, parts = [], []
    for block in blocks:
        kind = block.get("type")
        if kind == "tool_result":
            content = block.get("content")
            text = _text(content, "a tool's result") if content is not None else ""
            if block.get("is_error"):
                text = "The tool failed: " + text
            results.append({"type": "function_call_output", "call_id": block.get("tool_use_id"), "output": text})
        elif kind == "text":
            parts.append({"type": "input_text", "text": str(block.get("text") or "")})
        elif kind == "image":
            source = block.get("source") or {}
            if source.get("type") != "base64":
                raise Refused(400, "invalid_request_error", "the bridge passes on an image only as base64")
            parts.append({"type": "input_image", "image_url": f"data:{source.get('media_type')};base64,{source.get('data')}"})
        else:
            raise Refused(400, "invalid_request_error", f"the bridge cannot pass on a block of the kind {kind!r}")
    said = []
    if parts:
        plain = all(part["type"] == "input_text" for part in parts)
        said.append({"role": "user", "content": "\n\n".join(p["text"] for p in parts) if plain else parts})
    return results + said


def from_responses(reply, model, sent=None):
    """A reply of OpenAI's Responses API as a message of Anthropic's Messages API. The model's reasoning is its own,
    and is not passed on."""
    output = reply.get("output")
    if not isinstance(output, list):
        raise Refused(502, "api_error", "the provider's reply has no output in it")
    content, refused = [], False
    for item in output:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
            for part in item.get("content") or []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "output_text" and part.get("text"):
                    content.append({"type": "text", "text": str(part["text"])})
                elif part.get("type") == "refusal":
                    content.append({"type": "text", "text": str(part.get("refusal") or "")})
                    refused = True
        elif item.get("type") == "function_call":
            content.append({"type": "tool_use", "id": _tool_id(item.get("call_id")), "name": item.get("name"),
                            "input": _arguments(item.get("arguments"))})
    why = (reply.get("incomplete_details") or {}).get("reason")
    if refused or why == "content_filter":
        stop = "refusal"
    elif any(block["type"] == "tool_use" for block in content):
        stop = "tool_use"
    elif reply.get("status") == "incomplete" and why == "max_output_tokens":
        stop = "max_tokens"
    else:
        stop = "end_turn"
    return {"id": "msg_bridge_" + secrets.token_hex(12), "type": "message", "role": "assistant", "model": model,
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "usage": _usage(reply.get("usage"), sent, content, ("input_tokens", "output_tokens", "input_tokens_details"))}


def to_anthropic(reply, model, sent=None):
    """An upstream's reply of the Chat Completions API, as a message of Anthropic's Messages API. SENT: the
    messages it was given, to reckon the tokens in by, if the upstream counted none."""
    try:
        choice = reply["choices"][0]
        said = choice.get("message") or {}
    except (KeyError, IndexError, TypeError, AttributeError):
        raise Refused(502, "api_error", "the provider's reply has no choice in it")
    content = []
    text = said.get("content")
    if isinstance(text, list):  # some servers give the text in parts
        text = "".join(str(part.get("text") or "") for part in text if isinstance(part, dict))
    if text:
        content.append({"type": "text", "text": str(text)})
    if said.get("refusal"):
        content.append({"type": "text", "text": str(said["refusal"])})
    for call in said.get("tool_calls") or []:
        function = call.get("function") or {}
        content.append({"type": "tool_use", "id": _tool_id(call.get("id")), "name": function.get("name"),
                        "input": _arguments(function.get("arguments"))})
    stop = STOPS.get(choice.get("finish_reason"), "end_turn")
    if said.get("refusal"):
        stop = "refusal"
    elif any(block["type"] == "tool_use" for block in content):
        stop = "tool_use"  # some servers say "stop" when the model called a tool
    return {"id": "msg_bridge_" + secrets.token_hex(12), "type": "message", "role": "assistant", "model": model,
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "usage": _usage(reply.get("usage"), sent, content)}


def _usage(usage, sent, content, names=("prompt_tokens", "completion_tokens", "prompt_tokens_details")):
    """The tokens of one call, in Anthropic's words: those read afresh, those read from the provider's cache, and
    those written. A server that counts none is reckoned at four characters a token, so that the session's caps
    still hold. NAMES: the API's own names for the tokens in, the tokens out, and the details of those in."""
    usage = usage if isinstance(usage, dict) else {}
    given_in, given_out = usage.get(names[0]), usage.get(names[1])
    if not isinstance(given_in, int) or given_in < 0:
        given_in = -(-len(json.dumps(sent or "")) // 4)
    if not isinstance(given_out, int) or given_out < 0:
        given_out = -(-len(json.dumps(content)) // 4)
    cached = (usage.get(names[2]) or {}).get("cached_tokens")
    cached = cached if isinstance(cached, int) and 0 <= cached <= given_in else 0
    return {"input_tokens": given_in - cached, "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": cached, "output_tokens": given_out}


def streamed(message):
    """MESSAGE as the events of a streamed reply. Every count is said again at the end, where zunde reads it."""
    def event(name, data):
        return f"event: {name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"

    usage = message["usage"]
    opened = dict(message, content=[], stop_reason=None, usage=dict(usage, output_tokens=1))
    lines = [event("message_start", {"type": "message_start", "message": opened})]
    for index, block in enumerate(message["content"]):
        if block["type"] == "tool_use":
            start = dict(block, input={})
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"], separators=(",", ":"))}
        else:
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": block["text"]}
        lines += [event("content_block_start", {"type": "content_block_start", "index": index, "content_block": start}),
                  event("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta}),
                  event("content_block_stop", {"type": "content_block_stop", "index": index})]
    lines += [event("message_delta", {"type": "message_delta",
                                      "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None},
                                      "usage": usage}),
              event("message_stop", {"type": "message_stop"})]
    return "".join(lines)


def from_upstream(status, body, host):
    """An upstream's error reply as one of Anthropic's: (status, kind, message)."""
    try:
        said = json.loads(body).get("error")
        said = said.get("message") if isinstance(said, dict) else said
    except (ValueError, AttributeError):
        said = None
    said = str(said or "")[:500]
    kind = ERROR_KINDS.get(status, "overloaded_error" if status in (503, 529) else "api_error")
    return status, kind, f"{host} answered {status}" + (f": {said}" if said else "")


def withheld(text, key):
    """TEXT with KEY taken out of it, wherever it stands."""
    return text.replace(key, WITHHELD) if key and len(key) >= 8 else text


def error_body(kind, message):
    return json.dumps({"type": "error", "error": {"type": kind, "message": message}}).encode()


# ---------------------------------------------------------------- the upstream


def on_this_machine(url):
    host = urllib.parse.urlsplit(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def upstream_problem(url):
    """Why URL cannot be an upstream; None if it can."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.query or parts.fragment \
            or parts.username or parts.password:
        return "the provider's address is https://HOST[:PORT][/PATH], such as https://api.openai.com/v1"
    if parts.scheme == "http" and not on_this_machine(url):
        return "a provider on another machine is reached over https alone"
    return None


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would send the key on to wherever the upstream points: it is refused."""

    def redirect_request(self, *args, **kwargs):
        return None


def _opener(roots):
    context = ssl.create_default_context(cafile=roots) if roots else ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects(),
                                       urllib.request.HTTPSHandler(context=context))


def _unreached(host, error):
    reason = getattr(error, "reason", error)
    if isinstance(reason, ssl.SSLError):
        return Refused(502, "api_error", f"the bridge could not make a TLS 1.3 connection to {host} with the "
                       f"post-quantum key exchange {GROUP} alone and a certificate it trusts, so nothing was sent: "
                       f"{reason}")
    return Refused(502, "api_error", f"the bridge could not reach {host}: {reason}")


def _redirected(host, status):
    return Refused(502, "api_error", f"{host} answered {status}, a redirect; the bridge follows none, so that the key "
                   f"goes to {host} alone")


def ask_upstream(upstream, key, request, roots=None, path="/chat/completions"):
    """Sends REQUEST to PATH at the upstream; returns its reply, a JSON object. Raises Refused for anything else."""
    host = urllib.parse.urlsplit(upstream).netloc
    sent = json.dumps(request).encode()
    call = urllib.request.Request(upstream.rstrip("/") + path, data=sent, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT,
        "Authorization": f"Bearer {key}"})
    try:
        with _opener(roots).open(call, timeout=UPSTREAM_WAIT_S) as answer:
            body = answer.read(LARGEST_REPLY + 1)
    except urllib.error.HTTPError as error:
        try:
            body = error.read(LARGEST_ERROR)
            retry = error.headers.get("retry-after")
        finally:
            error.close()
        if error.code < 400:
            raise _redirected(host, error.code)
        refused = Refused(*from_upstream(error.code, body, host))
        refused.retry_after = retry if retry and re.fullmatch(r"[0-9]{1,6}", retry) else None
        raise refused
    except (urllib.error.URLError, OSError) as error:
        raise _unreached(host, error)
    if len(body) > LARGEST_REPLY:
        raise Refused(502, "api_error", f"{host}'s reply is longer than the bridge reads")
    try:
        reply = json.loads(body)
    except ValueError:
        raise Refused(502, "api_error", f"{host} answered with something that is not JSON")
    if not isinstance(reply, dict):
        raise Refused(502, "api_error", f"{host} answered with something that is not a JSON object")
    return reply


def check(upstream, key, roots=None, anthropic_version=None):
    """Whether the upstream takes KEY: it reads the list of models, which costs nothing. Returns (works, why).
    ANTHROPIC_VERSION: the upstream is Anthropic's API, which takes the key as zunde's door sends it (X-Api-Key)."""
    host = urllib.parse.urlsplit(upstream).netloc
    if anthropic_version:
        call = urllib.request.Request(upstream.rstrip("/") + "/models?limit=1", headers={
            "Accept": "application/json", "User-Agent": USER_AGENT, "X-Api-Key": key,
            "Anthropic-Version": anthropic_version})
    else:
        call = urllib.request.Request(upstream.rstrip("/") + "/models", headers={
            "Accept": "application/json", "User-Agent": USER_AGENT, "Authorization": f"Bearer {key}"})
    try:
        with _opener(roots).open(call, timeout=30) as answer:
            answer.read(LARGEST_REPLY)
        return True, None
    except urllib.error.HTTPError as error:
        try:
            _, _, said = from_upstream(error.code, error.read(LARGEST_ERROR), host)
        finally:
            error.close()
        if error.code < 400:
            return False, _redirected(host, error.code).message
        said = withheld(said, key)
        return False, said if error.code in (401, 403) else said + "; try again"
    except (urllib.error.URLError, OSError) as error:
        return False, _unreached(host, error).message


# ------------------------------------------------------------------ the server


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def finish_request(self, request, client_address):
        # The handshake is made in the call's own thread, so a slow one holds up no other.
        request.settimeout(DOOR_WAIT_S)
        try:
            secured = self.context.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return
        self.RequestHandlerClass(secured, client_address, self)


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass  # nothing of a call is written anywhere

    def do_POST(self):
        self.server.bridge.answer(self)

    def do_GET(self):
        self.server.bridge.send(self, 405, "application/json", error_body("invalid_request_error", "POST alone"))

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_GET


class Bridge:
    def __init__(self, upstream, flavour, cert, key, roots=None, model=None):
        problem = upstream_problem(upstream)
        if problem:
            raise ValueError(problem)
        if flavour not in FLAVOURS:
            raise ValueError(f"the flavour is one of {', '.join(FLAVOURS)}")
        self.upstream, self.flavour, self.roots = upstream.rstrip("/"), flavour, roots
        # The model's name as its provider knows it, sent on in place of the name zunde's door knows it by, when
        # the provider's has characters zunde's policy does not take (door_name).
        self.model = model
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.load_cert_chain(cert, key)
        self.server = _Server(("127.0.0.1", 0), _Handler)
        self.server.context = context
        self.server.bridge = self
        self.port = self.server.server_address[1]

    def serve(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def send(self, handler, status, kind, body, retry_after=None):
        handler.send_response(status)
        handler.send_header("Content-Type", kind)
        handler.send_header("Cache-Control", "no-store")
        if retry_after:
            handler.send_header("Retry-After", retry_after)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(body)
        handler.close_connection = True

    def answer(self, handler):
        key = handler.headers.get("x-api-key") or ""
        try:
            if urllib.parse.urlsplit(handler.path).path != "/v1/messages":
                raise Refused(404, "not_found_error", "the bridge answers POST /v1/messages alone")
            length = handler.headers.get("Content-Length") or ""
            if not length.isdigit() or int(length) > LARGEST_CALL:
                raise Refused(413, "request_too_large", "the call is longer than the bridge reads")
            try:
                call = json.loads(handler.rfile.read(int(length)))
            except ValueError:
                raise Refused(400, "invalid_request_error", "the call is not JSON")
            if self.flavour == "openai":
                request = to_responses(call)
                if self.model:
                    request["model"] = self.model
                reply = ask_upstream(self.upstream, key, request, self.roots, "/responses")
                message = from_responses(reply, call["model"], request["input"])
            else:
                request = to_openai(call, self.flavour)
                if self.model:
                    request["model"] = self.model
                reply = ask_upstream(self.upstream, key, request, self.roots)
                message = to_anthropic(reply, call["model"], request["messages"])
        except Refused as refused:
            return self.send(handler, refused.status, "application/json",
                             error_body(refused.kind, withheld(refused.message, key)),
                             getattr(refused, "retry_after", None))
        # Whatever the provider said goes into the sandbox, which never holds the key: if the provider said it back,
        # it is taken out. The key's characters need no escaping in JSON, so it stands in the text as it is.
        if call.get("stream"):
            return self.send(handler, 200, "text/event-stream; charset=utf-8", withheld(streamed(message), key).encode())
        return self.send(handler, 200, "application/json", withheld(json.dumps(message), key).encode())


# --------------------------------------------------------------- run by a watch


def configuration(folder):
    """The OpenSSL configuration the bridge runs with, in FOLDER: the post-quantum key exchange alone."""
    path = os.path.join(folder, "openssl.cnf")
    _write_private(path, OPENSSL_CONF.encode())
    return path


def _write_private(path, data):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as file:
        file.write(data)


def certificates(folder, days=397):
    """Makes the bridge's certificate in FOLDER, under a root of its own. Returns (root, cert, key): the root is the
    only one zunde's door trusts for the bridge; its private key is deleted as soon as the certificate is signed."""
    openssl = shutil.which("openssl")
    if not openssl:
        raise OSError("the bridge needs the openssl command, to make its certificate")
    root, root_key = os.path.join(folder, "root.pem"), os.path.join(folder, "root.key")
    cert, key = os.path.join(folder, "bridge.pem"), os.path.join(folder, "bridge.key")
    quiet = {"cwd": folder, "umask": 0o077, "capture_output": True, "text": True,
             "env": {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OPENSSL_CONF": "/dev/null"}}
    curve = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-noenc"]
    try:
        made = subprocess.run([openssl, "req", "-x509", *curve, "-keyout", root_key, "-out", root, "-days", str(days),
                               "-subj", "/CN=QBuddy model bridge, made for one watch",
                               "-addext", "basicConstraints=critical,CA:TRUE",
                               "-addext", "keyUsage=critical,keyCertSign"], **quiet)
        if made.returncode == 0:
            made = subprocess.run([openssl, "req", "-x509", *curve, "-keyout", key, "-out", cert, "-days", str(days),
                                   "-CA", root, "-CAkey", root_key, "-subj", f"/CN={NAME}",
                                   "-addext", f"subjectAltName=DNS:{NAME}",
                                   "-addext", "basicConstraints=critical,CA:FALSE",
                                   "-addext", "keyUsage=critical,digitalSignature",
                                   "-addext", "extendedKeyUsage=serverAuth"], **quiet)
    finally:
        if os.path.exists(root_key):
            os.unlink(root_key)
    if made.returncode != 0:
        raise OSError(f"the bridge's certificate could not be made: {made.stderr.strip()[-300:]}")
    return root, cert, key


class Running:
    """The bridge as a process of its own, started by a watch for the cards; it ends when the watch does."""

    def __init__(self, folder, upstream, flavour, roots=None, model=None):
        self.folder = folder
        self.root, cert, key = certificates(folder)
        settings = {"upstream": upstream, "flavour": flavour, "cert": cert, "key": key, "roots": roots, "model": model}
        # In a process group of its own, as zunde's gateway is: Ctrl-C in a terminal signals the watch's group, and the
        # watch lets a card's session end before it closes the bridge.
        self.process = subprocess.Popen(
            [sys.executable, "-I", os.path.abspath(__file__), "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env=_environment(folder), process_group=0)
        self.process.stdin.write(json.dumps(settings) + "\n")
        self.process.stdin.flush()
        said = self.process.stdout.readline().strip()
        os.unlink(key)  # the bridge has read it, or failed to
        if not said.isdigit():
            self.process.kill()
            why = (said + " " + self.process.stderr.read()).strip()[-500:]
            self.close()
            raise OSError(f"the model bridge did not start: {why}")
        self.port = int(said)

    def provider_text(self, provider, credential):
        """zunde's model provider file for the bridge, from PROVIDER (QBuddy's own, a JSON object)."""
        return json.dumps(dict(provider, at={"host": NAME, "loopback_port": self.port}, roots=self.root,
                               credential=credential), indent=2)

    def running(self):
        return self.process.poll() is None

    def close(self):
        try:
            self.process.stdin.close()  # the bridge ends when it is closed
            self.process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()
        self.process.stderr.close()


def _environment(folder):
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OPENSSL_CONF": configuration(folder)}


def checked(folder, upstream, key, roots=None, anthropic_version=None):
    """Whether UPSTREAM takes KEY, asked by a bridge process, so with the post-quantum key exchange alone, through no
    proxy, following no redirect. ANTHROPIC_VERSION: as for check."""
    done = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "check"],
                          input=json.dumps({"upstream": upstream, "roots": roots,
                                            "anthropic_version": anthropic_version}) + "\n" + key + "\n",
                          capture_output=True, text=True, env=_environment(folder), timeout=60)
    try:
        said = json.loads(done.stdout)
        return bool(said["works"]), said.get("why")
    except (ValueError, KeyError, TypeError):
        return False, f"the bridge could not ask: {done.stderr.strip()[-300:]}"


def main(argv):
    if argv[1:2] == ["serve"]:
        settings = json.loads(sys.stdin.readline())
        bridge = Bridge(settings["upstream"], settings["flavour"], settings["cert"], settings["key"],
                        settings.get("roots"), settings.get("model"))
        bridge.serve()
        print(bridge.port, flush=True)
        sys.stdin.read()  # until the watch closes it, or ends
        os._exit(0)
    if argv[1:2] == ["check"]:
        settings = json.loads(sys.stdin.readline())
        works, why = check(settings["upstream"], sys.stdin.readline().strip(), settings.get("roots"),
                           settings.get("anthropic_version"))
        print(json.dumps({"works": works, "why": why}))
        return 0
    print("usage: bridge.py serve | check   (settings on standard input)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
