"""Bounded, shared preview work. Cancellation never releases a running worker."""

import asyncio
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import HTTPException

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="geometry-preview")
_lock = threading.RLock()
_inflight = {}


class PreviewBusy(RuntimeError):
    """Transient backpressure; do not count this as a failed derivative."""


def available_memory():
    """Account for both host memory and a container's cgroup limit."""
    limits = []
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                limits.append(int(line.split()[1]) * 1024)
                break
    except (OSError, ValueError):
        pass
    try:
        root = Path("/sys/fs/cgroup")
        maximum = (root / "memory.max").read_text().strip()
        if maximum != "max":
            limits.append(max(0, int(maximum) - int((root / "memory.current").read_text())))
    except (OSError, ValueError):
        pass
    return min(limits) if limits else None


def background_ready(root, *, allow_interactive=False):
    """Conservatively yield to interactive work and host resource pressure."""
    with _lock:
        # Cached kiosk thumbnails arrive continuously. A quiet-period timer
        # would starve reconciliation even when no renderer is busy.
        if _inflight and not allow_interactive:
            return False
    try:
        if shutil.disk_usage(root).free < 512 * 1024**2:
            return False
        available = available_memory()
        if available is not None and available < 512 * 1024**2:
            return False
        return os.getloadavg()[0] < max(2, (os.cpu_count() or 2) * 0.8)
    except (OSError, ValueError, StopIteration):
        return False


def _submit(key, function, args, background):
    with _lock:
        if key in _inflight:
            return _inflight[key]
        if len(_inflight) >= 2 or (background and _inflight):
            raise PreviewBusy("Preview renderer is busy")
        future = _pool.submit(function, *args)
        _inflight[key] = future

        def release(done):
            with _lock:
                if _inflight.get(key) is done:
                    del _inflight[key]

        future.add_done_callback(release)
        return future


def render_background(key, function, *args):
    return _submit(key, function, args, True).result()


async def render(function, *args, key=None):
    key = key if key is not None else object()
    deadline = time.monotonic() + 15
    while True:
        try:
            future = _submit(key, function, args, False)
            # A disconnected client must not cancel work shared by another client.
            return await asyncio.shield(asyncio.wrap_future(future))
        except PreviewBusy as error:
            if time.monotonic() >= deadline:
                raise HTTPException(503, "Preview renderer is busy; retry shortly.") from error
            await asyncio.sleep(0.25)
