"""Deterministic independent venue emulator.

The emulator reports synthetic facts from its own state. It never imports L.C.
and never turns a no-fill outcome into an execution event.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from random import Random
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from cannae_kernel.absence import AbsenceKind, Absent, Recorded
from cannae_kernel.canonical import digest
from cannae_kernel.clocks import EventTimes
from cannae_kernel.envelopes import ExecutionEvent
from cannae_kernel.ids import EventId, IntentId, LifecycleId, OrderId
from cannae_kernel.provenance import Provenance
from cannae_kernel.session import BusinessDate, MarketSession, SessionContext
from pydantic import BaseModel, ConfigDict, Field

__all__ = ["VenueEmulator", "VenueOrder", "VenueOutcome", "VenueResult"]

_SATURDAY = 5


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class VenueOutcome(StrEnum):
    FILL = "FILL"
    PARTIAL_FILL = "PARTIAL_FILL"
    NO_FILL = "NO_FILL"
    LATE_FILL = "LATE_FILL"
    OVERFILL = "OVERFILL"


class VenueOrder(_Record):
    lifecycle_id: LifecycleId
    order_id: OrderId
    intent_id: IntentId
    intent_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    quantity: Decimal = Field(gt=0)
    limit_price: Decimal = Field(gt=0)
    policy_expires_at: datetime
    session: SessionContext


class VenueExecutionReport(_Record):
    execution_id: str = Field(min_length=1)
    order_id: OrderId
    intent_id: IntentId
    venue: str = Field(min_length=1)
    quantity: Decimal = Field(gt=0)
    price: Decimal = Field(gt=0)
    outcome: Literal["FILL", "PARTIAL_FILL", "LATE_FILL", "OVERFILL"]
    trade_date: date | None = Field(default=None, exclude_if=lambda value: value is None)
    session: MarketSession | None = Field(default=None, exclude_if=lambda value: value is None)
    session_row: str | None = Field(default=None, exclude_if=lambda value: value is None)
    session_table_sha256: str | None = Field(default=None, exclude_if=lambda value: value is None)


class VenueResult(_Record):
    event: Recorded[ExecutionEvent] | Absent
    report: Recorded[VenueExecutionReport] | Absent


def _kernel_id(prefix: str, seed: str) -> str:
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    raw = hashlib.sha256(seed.encode()).digest()
    value = int.from_bytes(raw[:16], "big") & ((1 << 128) - 1)
    chars = []
    for _ in range(26):
        value, index = divmod(value, 32)
        chars.append(alphabet[index])
    chars[-1] = alphabet[alphabet.index(chars[-1]) % 8]
    return prefix + "".join(reversed(chars))


class VenueEmulator:
    """One deterministic venue whose outcome is selected explicitly for testing."""

    def __init__(
        self, *, seed: int, venue: str = "VENUE-SYNTHETIC", venue_family: str = "NASDAQ"
    ) -> None:
        self._seed = seed
        self._venue = venue
        self._venue_family = venue_family
        folder = Path(__file__).parents[1] / "lc/vendor/atreides-calendar"
        self._source = json.loads((folder / "source.json").read_bytes())
        raw = (folder / "us_equities.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != self._source["sha256"]:
            raise ValueError("VENUE_SESSION_SOURCE checksum mismatch")
        self._table = json.loads(raw)
        if self._table["schema_version"] != "atreides.market_calendar/2":
            raise ValueError("VENUE_SESSION_SOURCE requires the version 2 session table")
        self._rows = tuple(
            row for row in self._table["rows"] if row["venue_family"] == venue_family
        )
        if not self._rows:
            raise ValueError("VENUE_FAMILY_NOT_REGISTERED")

    @property
    def session_table_sha256(self) -> str:
        return str(self._source["sha256"])

    def stated_session(self, event_time: datetime) -> tuple[SessionContext, str]:
        """Venue authority applies its pinned rows; gates consume this statement.

        Nasdaq post-trade FAQ: "transactions executed after 8:00 p.m. on a Calendar
        Day will be considered to have a Trade Date of the next Calendar Day".
        Pinned text SHA-256:
        bf24ec9711d916a6ba77d1228da3c605fb48d9a721d6afc53035ff37cc39e3ca.
        Each interval and its holiday exclusion cites primary text in the table.
        """
        if event_time.tzinfo is None or event_time.utcoffset() is None:
            raise ValueError("VENUE_CLOCK_NOT_ZONED")
        local = event_time.astimezone(ZoneInfo(self._table["timezone"]))
        early_dates = self._table["early_closes"].get(str(local.year))
        early_day = early_dates is not None and local.date().isoformat() in early_dates
        if time(9, 30) <= local.time() < time(20) and (
            self._venue_family != "CBOE_EDGX" and (early_dates is None or early_day)
        ):
            raise ValueError("SESSION_EARLY_CLOSE_TO_VERIFY_AGAINST_PRIMARY_TEXT")
        row: dict[str, Any] | None = next(
            (
                candidate
                for candidate in self._rows
                if (
                    candidate["session"] not in {"REGULAR", "POST_MARKET"}
                    or (
                        candidate.get("early_calendar_unknown_only", False)
                        if early_dates is None
                        else not candidate.get("early_calendar_unknown_only", False)
                        and candidate.get("early_close_only", False) == early_day
                    )
                )
                and time.fromisoformat(candidate["open"]) <= local.time()
                and (
                    candidate["close_next_day"]
                    or local.time() < time.fromisoformat(candidate["close"])
                )
            ),
            None,
        )
        if row is None or row["status"] != "VERIFIED":
            raise ValueError("SESSION_CLOSED: no verified venue session row")
        trade_date = local.date() + timedelta(days=row["trade_date_offset"])
        holidays = self._table["holidays"].get(str(trade_date.year))
        if holidays is None:
            raise ValueError("SESSION_CALENDAR_UNAVAILABLE")
        if trade_date.weekday() >= _SATURDAY or trade_date.isoformat() in holidays:
            raise ValueError("SESSION_CLOSED: trade date is not a business day")
        context = SessionContext(
            session=MarketSession(row["session"]),
            business_date=BusinessDate(
                value=trade_date,
                calendar="US_EQUITIES",
                established_by=(
                    f"synthetic venue {self._venue}; row {row['row_id']}; "
                    f"Atreides {self._source['commit']}; sha256:{self._source['sha256']}"
                ),
            ),
        )
        return context, row["row_id"]

    def execute(
        self,
        order: VenueOrder,
        *,
        outcome: VenueOutcome,
        event_time: datetime,
    ) -> VenueResult:
        if outcome is VenueOutcome.NO_FILL:
            absent = Absent(
                kind=AbsenceKind.NOTHING_RECORDED,
                reason="venue reported no fill; no execution event exists",
            )
            return VenueResult(event=absent, report=absent)

        session, session_row = self.stated_session(event_time)
        rng = Random(self._seed)
        if outcome is VenueOutcome.PARTIAL_FILL:
            quantity = order.quantity / Decimal(2)
        elif outcome is VenueOutcome.OVERFILL:
            quantity = order.quantity + Decimal(1)
        else:
            quantity = order.quantity
        observed_at = event_time
        if outcome is VenueOutcome.LATE_FILL and event_time <= order.policy_expires_at:
            observed_at = order.policy_expires_at
        processing_time = observed_at
        execution_id = f"synthetic-{self._seed}-{rng.randrange(1_000_000):06d}"
        report = VenueExecutionReport(
            execution_id=execution_id,
            order_id=order.order_id,
            intent_id=order.intent_id,
            venue=self._venue,
            quantity=quantity,
            price=order.limit_price,
            trade_date=session.business_date.value,
            session=session.session,
            session_row=session_row,
            session_table_sha256=self._source["sha256"],
            outcome=cast(Literal["FILL", "PARTIAL_FILL", "LATE_FILL", "OVERFILL"], outcome.value),
        )
        event = ExecutionEvent(
            event_id=EventId(_kernel_id("evt_", execution_id)),
            lifecycle_id=order.lifecycle_id,
            intent_id=order.intent_id,
            intent_digest=order.intent_digest,
            times=EventTimes(
                event_time=event_time,
                observation_time=observed_at,
                processing_time=processing_time,
                decision_time=None,
            ),
            session=session,
            provenance=Provenance.FACT_SYNTHETIC,
            payload_digest=digest(report),
        )
        return VenueResult(
            event=Recorded[ExecutionEvent](value=event),
            report=Recorded[VenueExecutionReport](value=report),
        )


class VenueDayClosure:
    """Synthetic venue authority for the supported overnight DAY closures only.

    Securities and Exchange Commission Nasdaq order 34-105199: "designated to
    deactivate after 4:00 AM ET will deactivate at the conclusion of the Night Session
    at 4:00 AM ET." See pinned
    f8e761c51b6f00b9b01987a3c38f3cc0cb4760b911425274bd831b9892025944.
    EDGX order 34-105587: DAY orders "will expire at the end of Regular Trading
    Hours"; source 259d80e4c9c5f398b861a58c6e9f76b17cae8a98abbefe6a3c25b5562bd1ed32.
    Other DAY interpretations remain TO_VERIFY_AGAINST_PRIMARY_TEXT. EDGX early
    closes use its separately pinned regular-session row. This authority states the closed
    trade date; the order-management gate reads it without inspecting a timestamp.
    """

    def __init__(self, *, venue: VenueEmulator, clock: Callable[[], datetime]) -> None:
        self._venue = venue
        self._clock = clock

    def closed_session(self) -> tuple[SessionContext, str]:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("VENUE_CLOCK_NOT_ZONED")
        local = now.astimezone(ZoneInfo(self._venue._table["timezone"]))
        family = self._venue._venue_family
        if family == "NASDAQ":
            row = next(
                row
                for row in self._venue._rows
                if row["session"] == "OVERNIGHT" and not row["close_next_day"]
            )
        elif family == "CBOE_EDGX":
            early = self._venue._table["early_closes"].get(str(local.year))
            if early is None:
                raise ValueError("DAY_EARLY_CLOSE_TO_VERIFY_AGAINST_PRIMARY_TEXT")
            early_day = local.date().isoformat() in early
            row = next(
                row
                for row in self._venue._rows
                if row["session"] == "REGULAR"
                and row.get("early_close_only", False) == early_day
                and not row.get("early_calendar_unknown_only", False)
            )
        else:
            raise ValueError("DAY_EXPIRY_TO_VERIFY_AGAINST_PRIMARY_TEXT")
        cutoff = time.fromisoformat(row["close"])
        if not cutoff <= local.time() < time(21):
            raise ValueError("DAY_SESSION_NOT_CLOSED")
        # Only the venue authority derives the just-closed session's calendar day.
        statement, _ = self._venue.stated_session(local.replace(hour=3, minute=0, second=0))
        return statement, family
