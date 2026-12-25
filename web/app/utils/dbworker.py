"""One row per active subscription. A pending notification lives in that same row."""

import asyncio
import time
from functools import wraps
from pathlib import Path
from uuid import uuid4

from peewee import BigIntegerField, BooleanField, IntegerField, Model, SqliteDatabase, TextField

from .data_requests import Journey, Trip
from .date_strings import now

FOLLOW_LIMIT = "Можно отслеживать до семи рейсов и трёх дат."

database = SqliteDatabase(None, pragmas={"journal_mode": "wal", "busy_timeout": 5000})


class Subscription(Model):
    id = TextField(primary_key=True, default=lambda: uuid4().hex)
    user_id = BigIntegerField(index=True)
    departure = TextField()
    destination = TextField()
    day = TextField()
    time = TextField()  # empty for a date opening
    places = IntegerField()
    # NULL means watching, 0 means the date opened, otherwise the available trip ID.
    pending = BigIntegerField(null=True)
    attempts = IntegerField(default=0)
    retry_at = BigIntegerField(default=0)

    class Meta:
        database = database
        indexes = ((("user_id", "departure", "destination", "day", "time"), True),)

    def journey(self):
        return Journey(
            departure=self.departure,
            destination=self.destination,
            date=self.day,
            time=self.time,
            places=self.places,
            trip_id=self.pending,
        )


class SavedRoute(Model):
    user_id = BigIntegerField()
    departure = TextField()
    destination = TextField()
    favorite = BooleanField(default=False)
    last_used = BigIntegerField(default=0)

    class Meta:
        database = database
        indexes = ((("user_id", "departure", "destination"), True),)


def query(func):
    """Keep the entire query and its connection on the same worker thread."""

    @wraps(func)
    async def run(*args, **kwargs):
        def execute():
            with database.connection_context():
                return func(*args, **kwargs)

        return await asyncio.to_thread(execute)

    return run


async def initialize(path: str):
    def setup():
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        database.init(path)
        with database.connection_context():
            database.create_tables([Subscription, SavedRoute], safe=True)

    await asyncio.to_thread(setup)


@query
def follow(user_id: int, journey: Journey) -> str:
    fields = {
        "user_id": user_id,
        "departure": journey.departure,
        "destination": journey.destination,
        "day": journey.date,
        "time": journey.time,
    }
    with database.atomic("IMMEDIATE"):
        existing = Subscription.get_or_none(**fields)
        if existing:
            if existing.places == journey.places:
                return "Уже отслеживается."
            # A new identity prevents an in-flight delivery from closing a new subscription.
            existing.delete_instance()
        kind = (Subscription.time != "") if journey.time else (Subscription.time == "")
        count = Subscription.select().where(Subscription.user_id == user_id, kind).count()
        if count >= (7 if journey.time else 3):
            return FOLLOW_LIMIT
        Subscription.create(**fields, places=journey.places)
    return "Отслеживание включено."


@query
def subscriptions(user_id: int):
    return list(
        Subscription.select()
        .where(Subscription.user_id == user_id)
        .order_by(Subscription.day, Subscription.time)
    )


@query
def remove(user_id: int, key: str, is_date: bool):
    kind = (Subscription.time == "") if is_date else (Subscription.time != "")
    return (
        Subscription.delete()
        .where(Subscription.user_id == user_id, Subscription.id == key, kind)
        .execute()
    )


@query
def stats():
    return (
        Subscription.select(Subscription.user_id).distinct().count(),
        Subscription.select().where(Subscription.time != "").count(),
    )


@query
def clear_expired():
    current = now()
    day = current.date().isoformat()
    Subscription.delete().where(
        (Subscription.day < day)
        | (
            (Subscription.day == day)
            & (Subscription.time != "")
            & (Subscription.time <= current.strftime("%H:%M"))
        )
    ).execute()


@query
def routes(include_dates: bool):
    rows = Subscription.select(
        Subscription.day, Subscription.departure, Subscription.destination
    ).where(Subscription.pending.is_null())
    if not include_dates:
        rows = rows.where(Subscription.time != "")
    return list(rows.distinct().tuples())


@query
def enqueue(day, departure, destination, trips: list[Trip], include_dates: bool):
    match = (
        (Subscription.day == day)
        & (Subscription.departure == departure)
        & (Subscription.destination == destination)
        & Subscription.pending.is_null()
    )
    with database.atomic("IMMEDIATE"):
        if include_dates and trips:
            Subscription.update(pending=0).where(match, Subscription.time == "").execute()
        for trip in trips:
            if trip.date == day and trip.free_places > 0:
                Subscription.update(pending=trip.id).where(
                    match, Subscription.time == trip.time, Subscription.places <= trip.free_places
                ).execute()


@query
def due(timestamp: int):
    return list(
        Subscription.select()
        .where(Subscription.pending.is_null(False), Subscription.retry_at <= timestamp)
        .order_by(Subscription.retry_at, Subscription.id)
        .limit(100)
    )


@query
def still_pending(key):
    return (
        Subscription.select()
        .where(Subscription.id == key, Subscription.pending.is_null(False))
        .exists()
    )


@query
def defer(key, timestamp):
    Subscription.update(attempts=Subscription.attempts + 1, retry_at=timestamp).where(
        Subscription.id == key
    ).execute()


@query
def route_lists(uid: int):
    rows = (
        SavedRoute.select().where(SavedRoute.user_id == uid).order_by(SavedRoute.last_used.desc())
    )
    items = list(rows)
    return {
        "favorites": [(r.departure, r.destination) for r in items if r.favorite],
        "recent": [(r.departure, r.destination) for r in items if r.last_used],
    }


@query
def update_route(uid: int, departure: str, destination: str, favorite: bool | None = None):
    with database.atomic("IMMEDIATE"):
        row, _ = SavedRoute.get_or_create(user_id=uid, departure=departure, destination=destination)
        if favorite is None:
            row.last_used = time.time_ns()
        else:
            row.favorite = favorite
        row.save()
        owner = SavedRoute.user_id == uid
        recent = (
            SavedRoute.select(SavedRoute.id)
            .where(owner)
            .order_by(SavedRoute.last_used.desc())
            .limit(6)
        )
        SavedRoute.update(last_used=0).where(owner, SavedRoute.id.not_in(recent)).execute()
        SavedRoute.delete().where(owner, ~SavedRoute.favorite, SavedRoute.last_used == 0).execute()


@query
def clear_history(uid: int):
    with database.atomic("IMMEDIATE"):
        SavedRoute.delete().where(SavedRoute.user_id == uid, ~SavedRoute.favorite).execute()
        SavedRoute.update(last_used=0).where(SavedRoute.user_id == uid).execute()
