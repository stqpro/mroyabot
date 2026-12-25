"""Small public calendar cache. Booking and schedule reads always bypass it."""

import asyncio
import time
from collections import OrderedDict
from datetime import date, timedelta

from .utils.data_requests import ApiError, Prosta, Schedule
from .utils.date_strings import expired, now


class Availability:
    def __init__(self, api: Prosta):
        self.api = api
        self.cache = OrderedDict()
        self.limit = asyncio.Semaphore(3)
        self.pending = {}

    def remember(self, day: str, departure: str, destination: str, schedule: Schedule):
        key = (day, departure, destination)
        # Keep only public departure times and counts, never vehicle or driver data.
        entries = [(trip.time, trip.free_places) for trip in schedule.trips]
        self.cache[key] = (time.monotonic() + 60, entries)
        self.cache.move_to_end(key)
        if len(self.cache) > 512:
            self.cache.popitem(last=False)
        return entries

    async def fetch(self, key):
        try:
            async with asyncio.timeout(9), self.limit:
                schedule = await self.api.schedule(*key, availability_only=True)
            return self.remember(*key, schedule)
        except (ApiError, TimeoutError):
            return None
        finally:
            self.pending.pop(key, None)

    async def day(self, day, departure, destination, earliest, latest):
        key = (day, departure, destination)
        until, entries = self.cache.get(key, (0, None))
        if time.monotonic() >= until:
            if key not in self.pending:
                self.pending[key] = asyncio.create_task(self.fetch(key))
            entries = await asyncio.shield(self.pending[key])
        if entries is None:
            return {"date": day, "status": "unknown"}
        current = now()
        seats = [n for t, n in entries if earliest <= t <= latest and not expired(day, t, current)]
        return {
            "date": day,
            "status": "available" if any(seats) else "full" if seats else "empty",
            "max_places": max(seats, default=0),
        }

    async def week(
        self, start: date, last: date, departure: str, destination: str, earliest: str, latest: str
    ):
        return await asyncio.gather(
            *(
                self.day(
                    (start + timedelta(days=i)).isoformat(),
                    departure,
                    destination,
                    earliest,
                    latest,
                )
                for i in range(min(7, (last - start).days + 1))
            )
        )
