"""Liveness heartbeat for the Piopiy worker.

The worker is a plain asyncio process with no HTTP server, so the image's web health check can never pass.
Instead it touches a file every few seconds from a task on the same event loop that serves every Piopiy
account. A file that stops being updated means the loop is hung or the process is gone, and the container
health check (file age) reports unhealthy.
"""

import asyncio
import os
from pathlib import Path

HEARTBEAT_FILE = os.getenv("PIOPIY_HEARTBEAT_FILE", "/tmp/piopiy_worker_heartbeat")
HEARTBEAT_INTERVAL_SECONDS = 10.0


def beat(path: str = HEARTBEAT_FILE) -> None:
    """Record that the worker is alive right now (creates the file, or refreshes its modified time)."""
    Path(path).touch()


async def beat_forever(path: str = HEARTBEAT_FILE, interval: float = HEARTBEAT_INTERVAL_SECONDS) -> None:
    """Refresh the heartbeat until cancelled. A failed write is skipped, never fatal to the worker."""
    while True:
        try:
            beat(path)
        except OSError:
            pass
        await asyncio.sleep(interval)
