"""Read a Server-Sent Events body in tests, as a browser would (spec 04, R41)."""

import json
from typing import Any


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    """Split a whole SSE body into `(event, data)` pairs, in order.

    sse-starlette ends lines with `\\r\\n`; a blank line ends an event; lines starting with `:`
    are comments (keep-alive pings) and are skipped. Every `data` in this API is one JSON object.
    """
    events: list[tuple[str, dict[str, Any]]] = []
    name = "message"
    data: list[str] = []
    for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line == "":
            if data:
                events.append((name, json.loads("\n".join(data))))
            name, data = "message", []
        elif line.startswith(":"):
            continue
        else:
            field, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if field == "event":
                name = value
            elif field == "data":
                data.append(value)
    if data:
        events.append((name, json.loads("\n".join(data))))
    return events


def names(events: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """Just the event names, for order checks."""
    return [name for name, _ in events]
