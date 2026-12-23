"""The deterministic pass applied to Messages API requests and to the events of a streamed reply.

Only text changes. The shape of the body, every field, header and `cache_control` stays as it was, because
Anthropic pairs beta headers with body fields and refuses a body that a gateway reshaped (code.claude.com,
llm-gateway-protocol). Thinking blocks are never touched: Anthropic checks their signatures. So thinking text
is not restored either; it keeps its placeholders, and it is sent back exactly as it came.

The pass cannot read pictures and PDFs, so it leaves them out and says so in their place (decision 84).
Refusing them would end the whole conversation: Claude Code sends them again with every request. A block
of a kind this pass does not know may hold anything, so then the request is refused.
"""

import copy
import re
from typing import Any

from plank.server.redaction.text import RedactionError, Restorer, Table, json_string

# Thinking is checked by its signature. Tool changes and tool references (what a tool search found) only name
# or define tools: tool authors' text, never CAD
UNTOUCHED = {"thinking", "redacted_thinking", "tool_addition", "tool_removal", "tool_reference"}
LEFT_OUT = {
    "image": "[Plank left out a picture here, because it cannot check pictures for values from the CAD. Tell"
    " the person, and ask for what you need in words.]",
    "document": "[Plank left out a PDF here, because it cannot check PDFs for values from the CAD. Tell the"
    " person, and ask for what you need as text.]",
}
_ARGUMENT = re.compile(r"[A-Za-z_]+")


def redact_request(body: dict[str, Any], table: Table) -> dict[str, Any]:
    """A copy of a request body with every text redacted. Raises RedactionError for what it cannot check."""
    try:
        return _redacted(body, table)
    except (AttributeError, KeyError, TypeError) as error:
        raise RedactionError("a message has an unknown form") from error


def _redacted(body: dict[str, Any], table: Table) -> dict[str, Any]:
    """Makes new objects only on the way to a changed text, and shares the rest with `body`."""
    body = dict(body)
    if isinstance(body.get("system"), str):
        body["system"] = table.redact(body["system"])
    elif isinstance(body.get("system"), list):
        body["system"] = [_block(block, table) for block in body["system"]]
    elif body.get("system") is not None:
        raise RedactionError("the system prompt has an unknown form")
    if "messages" in body:
        body["messages"] = [_message(message, table) for message in body["messages"]]
    return body  # `tools` stays as it was: written by the tools' authors, and full of ordinary numbers


def _message(message: dict[str, Any], table: Table) -> dict[str, Any]:
    content = message.get("content")
    if isinstance(content, str):
        return message | {"content": table.redact(content)}
    if isinstance(content, list):
        return message | {"content": [_block(block, table) for block in content]}
    raise RedactionError("a message has content of an unknown form")


def _block(block: Any, table: Table) -> Any:
    if not isinstance(block, dict):
        raise RedactionError("a content block is not an object")
    kind = block.get("type")
    if kind in UNTOUCHED:
        return block
    if kind in LEFT_OUT:
        kept = {key: block[key] for key in ("cache_control",) if key in block}
        return {"type": "text", "text": LEFT_OUT[kind]} | kept
    block = dict(block)
    if kind == "text":
        block["text"] = table.redact(block["text"])
        if block.get("citations"):  # they repeat text
            block["citations"] = _strings(block["citations"], table)
    elif kind in ("tool_use", "server_tool_use"):
        block["input"] = _input(block.get("input"), table)
    elif kind == "tool_result":
        content = block.get("content")
        if isinstance(content, str):
            block["content"] = table.redact(content)
        elif isinstance(content, list):
            block["content"] = [_block(inner, table) for inner in content]
        elif content is not None:
            raise RedactionError("a tool result has content of an unknown form")
    else:
        raise RedactionError(f"content of type '{kind}' cannot be checked for CAD values")
    return block


def _input(value: Any, table: Table) -> Any:
    """What a tool was called with. Its own argument names stay, because the tool's author wrote them. Names
    further inside can be anything: Claude Code keeps answers by the text of their question."""
    if not isinstance(value, dict):
        return _strings(value, table)
    return {
        key if _ARGUMENT.fullmatch(key) else table.redact(key): _strings(item, table)
        for key, item in value.items()
    }


def _strings(value: Any, table: Table) -> Any:
    if isinstance(value, str):
        return table.redact(value)
    if isinstance(value, list):
        return [_strings(item, table) for item in value]
    if isinstance(value, dict):
        return {table.redact(key): _strings(item, table) for key, item in value.items()}
    return value


def restore_message(message: dict[str, Any], table: Table) -> dict[str, Any]:
    """A whole (not streamed) reply with its placeholders restored in text and tool input. Thinking is left
    alone.
    """
    message = copy.deepcopy(message)
    for block in message.get("content", []):
        if block.get("type") == "text":
            block["text"] = table.restore(block["text"])
        elif block.get("type") == "tool_use":
            block["input"] = _restored(block.get("input"), table)
    return message


def _restored(value: Any, table: Table) -> Any:
    if isinstance(value, str):
        return table.restore(value)
    if isinstance(value, list):
        return [_restored(item, table) for item in value]
    if isinstance(value, dict):
        return {table.restore(key): _restored(item, table) for key, item in value.items()}
    return value


class StreamRestorer:
    """Restores the events of one streamed reply, in order. One Restorer per content block, by its index.

    A delta may come out shorter, or empty, when the end of its text could be the start of a placeholder. What
    was held back is given out in the next delta of that block, or in an extra delta just before its
    content_block_stop.
    """

    def __init__(self, table: Table):
        self._table = table
        self._blocks: dict[
            int, tuple[Restorer, str, str]
        ] = {}  # index -> restorer, delta type, its text field

    def events(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        kind = event.get("type")
        if kind == "content_block_start":
            block = event.get("content_block", {})
            if block.get("type") == "text":
                if block.get("text"):
                    raise RedactionError("a text block started with text")
                self._blocks[event["index"]] = (Restorer(self._table), "text_delta", "text")
            elif block.get("type") == "tool_use":
                if block.get("input"):
                    raise RedactionError("a tool block started with input")
                restorer = Restorer(self._table, escape=json_string)
                self._blocks[event["index"]] = (restorer, "input_json_delta", "partial_json")
            return [event]
        if kind == "content_block_delta" and event.get("index") in self._blocks:
            restorer, delta_type, field = self._blocks[event["index"]]
            delta = event.get("delta", {})
            if delta.get("type") != delta_type:
                raise RedactionError("a delta does not fit its block")
            event = copy.deepcopy(event)
            event["delta"][field] = restorer.feed(delta[field])
            return [event]
        if kind == "content_block_stop" and event.get("index") in self._blocks:
            restorer, delta_type, field = self._blocks.pop(event["index"])
            rest = restorer.finish()
            if not rest:
                return [event]
            last = {
                "type": "content_block_delta",
                "index": event["index"],
                "delta": {"type": delta_type, field: rest},
            }
            return [last, event]
        return [event]
