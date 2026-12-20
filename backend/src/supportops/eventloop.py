"""Event-loop selection.

psycopg 3's async mode cannot run on Windows' default ``ProactorEventLoop``; it needs a
``SelectorEventLoop``. uvicorn picks Proactor on Windows unless it is told otherwise (and
picks Selector only under ``--reload``), so we always pass this factory explicitly:

    uvicorn supportops.main:app --loop supportops.eventloop:selector_loop --no-proxy-headers

On Linux/macOS the selector loop is already the default, so this is a no-op there.
"""

import asyncio


def selector_loop() -> asyncio.AbstractEventLoop:
    """Create a selector event loop so async psycopg works on every OS (uvicorn/pytest hook)."""
    return asyncio.SelectorEventLoop()
