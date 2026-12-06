"""Market-session controls reading independent authorities and pinned publications.

Securities and Exchange Commission Release 34-106042 requires policies designed
"to prevent both trades and the display of prices outside the Overnight Price Bands".
Pinned SHA-256: 64062524ef40a58ecbebcd173393fca20b45e1bc5bd3424f3be244a0b880e0cb.
The exact dual-reference, percentage, minimum-offset and halt quotations are in
our checksum-pinned Atreides calendar. Prices come from the synthetic market-data
producer, never the order author's reference_price field.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from cannae_kernel.session import MarketSession, SessionContext

from lc.events import OrderEvent


class SessionAuthority(Protocol):
    @property
    def session_table_sha256(self) -> str: ...
    def stated_session(self, event_time: datetime) -> tuple[SessionContext, str]: ...


class ReferencePrice(Protocol):
    @property
    def fixed_at(self) -> datetime: ...
    @property
    def official_close(self) -> Decimal: ...
    @property
    def last_round_lot(self) -> Decimal: ...
    @property
    def leverage(self) -> Decimal: ...
    @property
    def regulatory_halt(self) -> bool: ...


class ClearingRouteReference(Protocol):
    @property
    def member(self) -> str: ...
    @property
    def counterparty(self) -> str: ...
    @property
    def kind(self) -> str: ...


class MarketDataAuthority(Protocol):
    def reference(self, issue: str, trade_date: date) -> ReferencePrice: ...
    def route(self, account_id: str) -> ClearingRouteReference: ...


@dataclass(frozen=True)
class SessionCheck:
    code: str
    passed: bool
    reason: str


@dataclass(frozen=True)
class SessionAccessResult:
    observed_at: datetime
    checks: tuple[SessionCheck, ...]
    session: SessionContext | None = None
    row_id: str | None = None
    table_sha256: str | None = None
    relationship_sha256: str | None = None

    @property
    def apply_day_collar(self) -> bool:
        return self.session is not None and self.session.session is not MarketSession.OVERNIGHT


def _publication(folder: str, filename: str) -> tuple[dict[str, Any], str]:
    base = Path(__file__).parent / "vendor" / folder
    source = json.loads((base / "source.json").read_bytes())
    raw = (base / filename).read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != source["sha256"]:
        raise ValueError("SESSION_PUBLICATION_CHECKSUM")
    return json.loads(raw), actual


class SessionAccess:
    """The composition root supplies a clock once; evaluate cannot supply time."""

    def __init__(
        self,
        clock: Callable[[], datetime],
        venue: SessionAuthority,
        market_data: MarketDataAuthority,
    ) -> None:
        self._clock = clock
        self._venue = venue
        self._market_data = market_data

    def evaluate(self, event: OrderEvent) -> SessionAccessResult:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("SESSION_AUTHORITY_CLOCK must be timezone-aware")
        terms = event.payload.terms
        if terms is None:
            raise ValueError("SESSION_ORDER_TERMS_ABSENT")
        try:
            table, table_sha = _publication("atreides-calendar", "us_equities.json")
            session, row_id = self._venue.stated_session(now)
            if table_sha != self._venue.session_table_sha256:
                raise ValueError("VENUE_SESSION_PUBLICATION_CHANGED")
            row = next(item for item in table["rows"] if item["row_id"] == row_id)
        except ValueError as exc:
            return SessionAccessResult(now, (SessionCheck("VENUE_SESSION", False, str(exc)),))
        accepted_type = terms.order_type.value in row["order_types"]
        checks = [
            SessionCheck("VENUE_SESSION", True, f"{session.session.value}: {row_id}"),
            SessionCheck(
                "SESSION_ORDER_TYPE" if accepted_type else "ORDER_TYPE_NOT_ACCEPTED_IN_SESSION",
                accepted_type,
                f"{terms.order_type.value} in {session.session.value}; pinned row {row_id}",
            ),
        ]
        relationship_sha = None
        if session.session is MarketSession.OVERNIGHT:
            checks.extend(self._band_checks(terms.issue, terms.control_price, session, table, row))
            relationship, relationship_sha = self._relationship(terms.account_id, session)
            checks.append(relationship)
        return SessionAccessResult(now, tuple(checks), session, row_id, table_sha, relationship_sha)

    def _band_checks(
        self,
        issue: str,
        price: Decimal,
        session: SessionContext,
        table: dict[str, Any],
        row: dict[str, Any],
    ) -> tuple[SessionCheck, ...]:
        try:
            reference = self._market_data.reference(issue, session.business_date.value)
            rule = next(
                item for item in table["band_rules"] if item["rule_id"] == row["band_rule_ref"]
            )
            if reference.fixed_at.tzinfo is None:
                raise ValueError("OVERNIGHT_REFERENCE_TIME_NOT_ZONED")
            if reference.fixed_at > self._clock():
                raise ValueError("OVERNIGHT_REFERENCE_FROM_FUTURE")
            fixed = reference.fixed_at.astimezone(ZoneInfo(table["timezone"]))
            if fixed.time().isoformat() != rule["last_round_lot_reference_time"]:
                raise ValueError("OVERNIGHT_REFERENCE_TIME_NOT_PINNED")
            minimum = Decimal(
                rule["low_close_minimum_offset"]
                if reference.official_close < Decimal(rule["low_close_threshold"])
                else rule["other_minimum_offset"]
            )
            low = min(reference.official_close, reference.last_round_lot)
            high = max(reference.official_close, reference.last_round_lot)
            percent = Decimal(rule["percentage"]) * reference.leverage
            offset = minimum * reference.leverage
            lower = low - max(low * percent, offset)
            upper = high + max(high * percent, offset)
            return (
                SessionCheck(
                    "OVERNIGHT_PRICE_BAND",
                    lower <= price <= upper,
                    f"SYNTHETIC independent dual references at {fixed.isoformat()}; "
                    f"[{lower}, {upper}], price {price}; {row['band_rule_ref']}",
                ),
                SessionCheck(
                    "OVERNIGHT_REGULATORY_HALT",
                    not reference.regulatory_halt,
                    "Pinned overnight regulatory-halt rejection; no automatic pause at band",
                ),
            )
        except (ValueError, StopIteration) as exc:
            return (SessionCheck("OVERNIGHT_PRICE_BAND", False, str(exc)),)

    def _relationship(
        self, account_id: str, session: SessionContext
    ) -> tuple[SessionCheck, str | None]:
        """Read the same owned publication used by Atreides clearing validation.

        SEC 34-105565: "maintain separate Special Representative and Qualified
        Special Representative relationships for overnight trading sessions."
        SHA-256: 7f2153672fb98afc40287d374d6e72bb4f69026e713a0836d99fceba3b976da0.
        FINRA guidance: "Trading Relationship validations do not apply to AGU
        clearing trades." AGU means Automated Give-Up. Pinned reminder SHA-256:
        688c9bb5bbd5ecd578947bc1a07f597405494f600fadfa2ef3dbbdc5854bb063.
        """
        try:
            route = self._market_data.route(account_id)
            document, sha = _publication("atreides-relationships", "clearing_relationships.json")
            if route.kind == "AGU":
                return SessionCheck(
                    "OVERNIGHT_RELATIONSHIP", True, "AGU excluded by pinned FINRA guidance"
                ), sha
            matches = [
                row
                for row in document["relationships"]
                if row["member"] == route.member
                and row["counterparty"] == route.counterparty
                and row["kind"] == route.kind
                and row["session"] == "OVERNIGHT"
                and date.fromisoformat(row["effective_date"]) <= session.business_date.value
                and (
                    row["retired_date"] is None
                    or session.business_date.value < date.fromisoformat(row["retired_date"])
                )
            ]
            passed = len(matches) == 1
            return SessionCheck(
                "OVERNIGHT_RELATIONSHIP" if passed else "OVERNIGHT_RELATIONSHIP_ABSENT",
                passed,
                f"SYNTHETIC {route.kind} {route.member}/{route.counterparty}; "
                f"owner {document['owner']}; publication {sha}",
            ), sha
        except ValueError as exc:
            return SessionCheck("OVERNIGHT_RELATIONSHIP_ABSENT", False, str(exc)), None
