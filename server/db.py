"""SQLite store for demo accounts, sessions and bookings.

Booking runs every clash check inside one BEGIN IMMEDIATE transaction, so two requests (two
tabs, or a double click) cannot both pass the checks and book overlapping times. A partial
unique index also stops the same slot being confirmed twice.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

from server.conflicts import clash_text, first_customer_clash, plan_self_clashes, unit_taken
from server.world import World

SESSION_HOURS = 12
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    full_name     TEXT NOT NULL,
    phone_number  TEXT,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings (
    id           INTEGER PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id),
    reference    TEXT NOT NULL,
    slot_id      TEXT NOT NULL,
    vendor_id    TEXT NOT NULL,
    package_id   TEXT NOT NULL,
    service      TEXT NOT NULL,
    date         TEXT NOT NULL,
    start_abs    INTEGER NOT NULL,
    end_abs      INTEGER NOT NULL,
    start_iso    TEXT NOT NULL,
    end_iso      TEXT NOT NULL,
    price        REAL NOT NULL,
    staff_id     TEXT NOT NULL,
    resource_id  TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('confirmed', 'cancelled')),
    created_at   TEXT NOT NULL,
    cancelled_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_confirmed_booking_per_slot ON bookings(slot_id) WHERE status = 'confirmed';
CREATE INDEX IF NOT EXISTS bookings_by_user ON bookings(user_id, status);
"""


class BookingConflict(Exception):
    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


class EmailTaken(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), **_SCRYPT)
    return hmac.compare_digest(digest.hex(), digest_hex)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # One shared connection for ":memory:" (tests); a file database opens one per call
        self._memory = sqlite3.connect(":memory:", check_same_thread=False) if self.path == ":memory:" else None
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = self._memory or sqlite3.connect(self.path, timeout=10, isolation_level=None)
        if self._memory is not None:
            conn.isolation_level = None
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            if self._memory is None:
                conn.close()

    # -- accounts ------------------------------------------------------------

    def register(self, email: str, password: str, full_name: str, phone_number: str | None) -> dict[str, Any]:
        with self.connect() as conn:
            try:
                cur = conn.execute(
                    "INSERT INTO users (email, full_name, phone_number, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                    (email.strip().lower(), full_name.strip(), phone_number, hash_password(password), _now().isoformat()))
            except sqlite3.IntegrityError as exc:
                raise EmailTaken(email) from exc
            return self.user(cur.lastrowid)

    def user(self, user_id: int) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT id, email, full_name, phone_number FROM users WHERE id = ?", (user_id,)).fetchone()
        return {**dict(row), "role": "customer", "is_active": True}

    def login(self, email: str, password: str) -> str | None:
        with self.connect() as conn:
            row = conn.execute("SELECT id, password_hash FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
            if not row or not verify_password(password, row["password_hash"]):
                return None
            token = secrets.token_urlsafe(32)
            conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                         (_token_hash(token), row["id"], (_now() + timedelta(hours=SESSION_HOURS)).isoformat()))
            return token

    def session_user(self, token: str) -> int | None:
        with self.connect() as conn:
            row = conn.execute("SELECT user_id, expires_at FROM sessions WHERE token_hash = ?",
                               (_token_hash(token),)).fetchone()
        if not row or datetime.fromisoformat(row["expires_at"]) <= _now():
            return None
        return int(row["user_id"])

    def logout(self, token: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))

    # -- bookings --------------------------------------------------------------

    def confirmed(self, user_id: int | None = None, conn: sqlite3.Connection | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM bookings WHERE status = 'confirmed'" + (" AND user_id = ?" if user_id is not None else "")
        args = (user_id,) if user_id is not None else ()
        if conn is not None:
            return [dict(r) for r in conn.execute(sql, args)]
        with self.connect() as c:
            return [dict(r) for r in c.execute(sql, args)]

    def bookings(self, user_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM bookings WHERE user_id = ? ORDER BY start_abs, id", (user_id,))]

    def book(self, world: World, user_id: int, slot_ids: Sequence[str],
             allow_short_travel: bool = False) -> list[dict[str, Any]]:
        """Confirm every slot or none. Raises BookingConflict with a reason per problem.

        ``allow_short_travel`` accepts a too-short drive between appointments (the customer confirmed a
        warning). Overlapping appointments and taken staff or resources are always refused.
        """
        if not slot_ids or len(set(slot_ids)) != len(slot_ids):
            raise BookingConflict(["Choose each time once."])
        unknown = [sid for sid in slot_ids if sid not in world.slots]
        if unknown:
            raise BookingConflict([f"Unknown time {sid}." for sid in unknown])
        slots = [world.slots[sid] for sid in slot_ids]
        clock_min = int(world.clock_iso[11:13]) * 60 + int(world.clock_iso[14:16])
        if any(world.abs_minutes(s)[0] < clock_min for s in slots):
            raise BookingConflict(["That time has already passed."])
        problems = plan_self_clashes(world, slots, allow_short_travel)
        if problems:
            raise BookingConflict(problems)

        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                everyone = self.confirmed(conn=conn)
                mine = [b for b in everyone if b["user_id"] == user_id]
                for slot in slots:
                    label = f"{slot['category']} at {world.vendors[slot['vendor_id']]['name']}"
                    clash = first_customer_clash(world, slot, mine)
                    if clash and not (allow_short_travel and clash.kind == "travel"):
                        problems.append(f"{label} {clash_text(world, clash)}.")
                    elif unit_taken(world, slot, everyone):
                        problems.append(f"{label} is no longer available.")
                if problems:
                    raise BookingConflict(problems)
                reference = "EB-" + secrets.token_hex(3).upper()
                created = _now().isoformat()
                ids = []
                for slot in slots:
                    record = world.records[slot["slot_id"]]
                    start_abs, end_abs = world.abs_minutes(slot)
                    cur = conn.execute(
                        "INSERT INTO bookings (user_id, reference, slot_id, vendor_id, package_id, service, date, start_abs,"
                        " end_abs, start_iso, end_iso, price, staff_id, resource_id, status, created_at)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', ?)",
                        (user_id, reference, slot["slot_id"], slot["vendor_id"], slot["package_id"], slot["category"],
                         slot["date"], start_abs, end_abs, record["start"], record["end"], float(slot["price_rm"]),
                         slot["staff_id"], slot["resource_id"], created))
                    ids.append(cur.lastrowid)
                conn.execute("COMMIT")
            except sqlite3.IntegrityError as exc:
                conn.execute("ROLLBACK")
                raise BookingConflict(["One of these times was just booked."]) from exc
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            marks = ",".join("?" * len(ids))
            return [dict(r) for r in conn.execute(f"SELECT * FROM bookings WHERE id IN ({marks}) ORDER BY start_abs", ids)]

    def cancel(self, user_id: int, booking_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute("UPDATE bookings SET status = 'cancelled', cancelled_at = ? WHERE id = ? AND user_id = ?"
                         " AND status = 'confirmed'", (_now().isoformat(), booking_id, user_id))
            row = conn.execute("SELECT * FROM bookings WHERE id = ? AND user_id = ?", (booking_id, user_id)).fetchone()
        return dict(row) if row else None
