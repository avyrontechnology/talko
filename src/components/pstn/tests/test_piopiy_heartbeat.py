import asyncio
import os
import time

import pytest

from src.components.pstn.providers.piopiy.heartbeat import beat, beat_forever


def _age_it(path, seconds: int = 600) -> None:
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_beat_creates_the_file_and_refreshes_its_age(tmp_path):
    path = tmp_path / "hb"
    beat(str(path))
    assert path.exists()
    _age_it(path)
    beat(str(path))
    assert time.time() - path.stat().st_mtime < 5


@pytest.mark.asyncio
async def test_beat_forever_keeps_refreshing_until_cancelled(tmp_path):
    path = tmp_path / "hb"
    task = asyncio.create_task(beat_forever(str(path), interval=0.01))
    await asyncio.sleep(0.05)
    _age_it(path)
    await asyncio.sleep(0.05)
    assert time.time() - path.stat().st_mtime < 5
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_a_failed_write_never_stops_the_heartbeat(tmp_path):
    folder = tmp_path / "later"
    path = folder / "hb"
    task = asyncio.create_task(beat_forever(str(path), interval=0.01))
    await asyncio.sleep(0.05)
    assert not task.done()
    folder.mkdir()
    await asyncio.sleep(0.05)
    assert path.exists()
    task.cancel()
