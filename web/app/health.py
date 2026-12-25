"""Private bot heartbeat and shared dependency probes. Never poll external APIs."""

import time
from pathlib import Path

HEARTBEAT = Path("/tmp/mroyabot-heartbeat")


def alive(path=HEARTBEAT):
    try:
        return 0 <= time.time() - path.stat().st_mtime < 65
    except OSError:
        return False


async def ready(redis):
    import asyncio

    from .utils import dbworker as db

    try:
        async with asyncio.timeout(2):
            return bool(await redis.ping() and await db.ready())
    except Exception:  # noqa: BLE001 - never disclose connection errors to callers
        return False


async def pulse(redis, path=HEARTBEAT):
    if await ready(redis):
        path.touch(mode=0o600)
    else:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(0 if alive() else 1)
