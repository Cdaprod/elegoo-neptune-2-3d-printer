"""Bound preview work even when the requesting browser disconnects."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="geometry-preview")
_slots = threading.BoundedSemaphore(2)


async def render(function, *args):
    if not _slots.acquire(blocking=False):
        raise HTTPException(503, "Preview renderer is busy. Close other previews and retry.")
    try:
        future = _pool.submit(function, *args)
    except BaseException:
        _slots.release()
        raise
    # Cancellation of an HTTP request cannot stop a running Python thread.
    # Retain its slot until the actual work finishes.
    future.add_done_callback(lambda _: _slots.release())
    return await asyncio.shield(asyncio.wrap_future(future))
