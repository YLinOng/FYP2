"""EasyBook demo API for the FYP2 IARS engine.

Run from the repo root:
    python -m uvicorn server.app:create_app --factory --reload --port 8000

The React frontend (frontend/) proxies /api/* here. Settings come from the environment (.env):
    EASYBOOK_DB     SQLite file for accounts and bookings (default server/.data/easybook.sqlite3)
    GEMINI_API_KEY  enables the A4 Gemini meaning fallback; without it requests run as A2
"""

# No `from __future__ import annotations`: FastAPI must evaluate the request models and
# dependencies defined inside create_app.
import os
import re
from pathlib import Path
from typing import Annotated, Any, Mapping

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Form, Header, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from common.paths import ENV_FILE, ROOT
from server.conflicts import clash_text, first_customer_clash, unit_taken
from server.db import BookingConflict, EmailTaken, Store
from server.planner import Binder, Planner, slot_view
from server.world import CATEGORIES, World, load_world

load_dotenv(ENV_FILE)

DATA_DIR = ROOT / "server" / ".data"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def create_app(db_path: str | Path | None = None, world: World | None = None) -> FastAPI:
    world = world or load_world()
    store = Store(db_path or os.environ.get("EASYBOOK_DB") or DATA_DIR / "easybook.sqlite3")
    planner = Planner(world, DATA_DIR)
    app = FastAPI(title="EasyBook demo API (FYP2 IARS)")

    # -- auth ------------------------------------------------------------------

    def _token(authorization: str | None) -> str | None:
        if authorization and authorization.lower().startswith("bearer "):
            return authorization[7:].strip() or None
        return None

    def optional_user(authorization: Annotated[str | None, Header()] = None) -> int | None:
        token = _token(authorization)
        return store.session_user(token) if token else None

    def current_user(user_id: Annotated[int | None, Depends(optional_user)]) -> int:
        if user_id is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Log in to continue.")
        return user_id

    class Registration(BaseModel):
        email: str = Field(max_length=254)
        password: str = Field(min_length=8, max_length=72)
        full_name: str = Field(min_length=1, max_length=150)
        phone_number: str | None = Field(default=None, max_length=30)

    @app.post("/accounts/register", status_code=201)
    def register(body: Registration) -> dict[str, Any]:
        if not _EMAIL.match(body.email.strip()):
            raise HTTPException(422, "Enter a valid email address.")
        if not body.full_name.strip():
            raise HTTPException(422, "Enter your full name.")
        try:
            return store.register(body.email, body.password, body.full_name, body.phone_number)
        except EmailTaken:
            raise HTTPException(409, "An account with this email already exists. Log in instead.")

    @app.post("/accounts/login")
    def login(username: Annotated[str, Form()], password: Annotated[str, Form()]) -> dict[str, str]:
        token = store.login(username, password)
        if not token:
            raise HTTPException(401, "Incorrect email or password.")
        return {"access_token": token, "token_type": "bearer"}

    @app.get("/accounts/me")
    def me(user_id: Annotated[int, Depends(current_user)]) -> dict[str, Any]:
        return store.user(user_id)

    @app.post("/accounts/logout", status_code=204)
    def logout(authorization: Annotated[str | None, Header()] = None) -> None:
        token = _token(authorization)
        if token:
            store.logout(token)

    # -- catalogue ---------------------------------------------------------------

    def shop_summary(vendor: Mapping[str, Any]) -> dict[str, Any]:
        packages = [p for p in world.packages.values() if p["vendor_id"] == vendor["vendor_id"]]
        return {"vendor_id": vendor["vendor_id"], "name": vendor["name"], "category": vendor["category"],
                "area": vendor["area"], "address": vendor["address"], "distance_from_kl_km": vendor["dist_from_kl_km"],
                "mean_review": vendor["mean_review"], "review_basis": vendor["review_basis"],
                "hours": _hours(vendor), "from_price": min(p["price_rm"] for p in packages),
                "durations": sorted({p["duration_min"] for p in packages})}

    @app.get("/world")
    def world_info() -> dict[str, Any]:
        counts = {c: sum(1 for v in world.vendors.values() if v["category"] == c) for c in CATEGORIES}
        return {"clock_iso": world.clock_iso, "dates": list(world.dates), "categories": counts,
                "fallback_available": planner.fallback_available, "cap_per_service": 12}

    @app.get("/catalogue/shops")
    def shops(category: str | None = None) -> list[dict[str, Any]]:
        if category is not None and category not in CATEGORIES:
            raise HTTPException(404, "Unknown category.")
        vendors = [v for v in world.vendors.values() if category is None or v["category"] == category]
        return [shop_summary(v) for v in sorted(vendors, key=lambda v: (-v["mean_review"], v["name"]))]

    @app.get("/catalogue/shops/{vendor_id}")
    def shop(vendor_id: str) -> dict[str, Any]:
        vendor = world.vendors.get(vendor_id)
        if not vendor:
            raise HTTPException(404, "Shop not found.")
        packages = sorted((p for p in world.packages.values() if p["vendor_id"] == vendor_id),
                          key=lambda p: (p["price_rm"], p["duration_min"], p["package_id"]))
        return {**shop_summary(vendor), "source_urls": vendor.get("source_urls", []),
                "packages": [{"package_id": p["package_id"], "name": p["name"], "duration_minutes": p["duration_min"],
                              "price": p["price_rm"], "price_basis": p["price_basis"]} for p in packages]}

    @app.get("/catalogue/shops/{vendor_id}/slots")
    def shop_slots(vendor_id: str, user_id: Annotated[int | None, Depends(optional_user)],
                   date: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$")) -> list[dict[str, Any]]:
        if vendor_id not in world.vendors:
            raise HTTPException(404, "Shop not found.")
        everyone = store.confirmed()
        mine = [b for b in everyone if b["user_id"] == user_id] if user_id else []
        my_slots = {b["slot_id"] for b in mine}
        out = []
        for raw in sorted((s for s in world.slots.values() if s["vendor_id"] == vendor_id and s["date"] == date),
                          key=lambda s: (s["start_min"], s["package_id"], s["slot_id"])):
            view = slot_view(world, raw)
            clash = None if raw["slot_id"] in my_slots else first_customer_clash(world, raw, mine)
            view["availability"] = ("yours" if raw["slot_id"] in my_slots else "clash" if clash
                                    else "taken" if unit_taken(world, raw, everyone) else "available")
            view["clash_reason"] = clash_text(world, clash) if clash else None
            out.append(view)
        return out

    # -- IARS plan search -------------------------------------------------------------

    class PlanRequest(BaseModel):
        text: str = Field(min_length=1, max_length=2000)
        previous_intent: dict[str, Any] | None = None
        use_fallback: bool = False

    class SearchRequest(BaseModel):
        intent: dict[str, Any]

    def binder_for(user_id: int) -> Binder:
        everyone = store.confirmed()
        return Binder(world, [b for b in everyone if b["user_id"] == user_id], everyone)

    @app.post("/iars/requests")
    def plan_request(body: PlanRequest, user_id: Annotated[int, Depends(current_user)]) -> dict[str, Any]:
        text = body.text.strip()
        if not text:
            raise HTTPException(422, "Describe your booking request.")
        binder = binder_for(user_id)
        if body.previous_intent:
            return planner.follow_up(text, body.previous_intent, binder)
        return planner.interpret(text, binder, use_fallback=body.use_fallback)

    @app.post("/iars/search")
    def plan_search(body: SearchRequest, user_id: Annotated[int, Depends(current_user)]) -> dict[str, Any]:
        return planner.search(body.intent, binder_for(user_id))

    # -- bookings ----------------------------------------------------------------------

    def booking_view(row: Mapping[str, Any]) -> dict[str, Any]:
        vendor = world.vendors[row["vendor_id"]]
        return {"id": row["id"], "reference": row["reference"], "status": row["status"], "slot_id": row["slot_id"],
                "service": row["service"], "vendor_id": row["vendor_id"], "vendor_name": vendor["name"],
                "area": vendor["area"], "address": vendor["address"], "package_id": row["package_id"],
                "package_name": world.packages[row["package_id"]]["name"], "date": row["date"],
                "start": row["start_iso"], "end": row["end_iso"], "price": row["price"],
                "created_at": row["created_at"], "cancelled_at": row["cancelled_at"]}

    class BookingRequest(BaseModel):
        slot_ids: list[str] = Field(min_length=1, max_length=3)
        allow_short_travel: bool = False

    @app.get("/bookings")
    def bookings(user_id: Annotated[int, Depends(current_user)]) -> list[dict[str, Any]]:
        return [booking_view(r) for r in store.bookings(user_id)]

    @app.post("/bookings", status_code=201)
    def book(body: BookingRequest, user_id: Annotated[int, Depends(current_user)]):
        try:
            rows = store.book(world, user_id, body.slot_ids, body.allow_short_travel)
        except BookingConflict as conflict:
            detail = "This booking can't be made: " + " ".join(conflict.problems)
            return JSONResponse({"detail": detail, "problems": conflict.problems}, status_code=409)
        return {"reference": rows[0]["reference"], "bookings": [booking_view(r) for r in rows]}

    @app.post("/bookings/{booking_id}/cancel")
    def cancel(booking_id: int, user_id: Annotated[int, Depends(current_user)]) -> dict[str, Any]:
        row = store.cancel(user_id, booking_id)
        if not row:
            raise HTTPException(404, "Booking not found.")
        return booking_view(row)

    return app


def _clock(minutes: int) -> str:
    minutes %= 1440
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _hours(vendor: Mapping[str, Any]) -> dict[str, Any]:
    special = {day: f"{_clock(h['open_min'])}-{_clock(h['close_min'])}"
               for day, h in (vendor.get("weekday_hours") or {}).items()}
    return {"usual": f"{_clock(vendor['open_min'])}-{_clock(vendor['close_min'])}",
            "closes_next_day": bool(vendor["close_day_offset"]), "by_weekday": special,
            "basis": vendor["hours_basis"]}

