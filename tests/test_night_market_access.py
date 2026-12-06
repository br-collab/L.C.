"""Night controls must consume independent session, quote and relationship facts."""

import ast
import inspect
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from cannae_kernel.disposition import Disposition
from test_market_access import (
    account_status,
    capacity_document,
    limits,
    locates,
    market_gate,
    order,
)

from emulators import market_data
from lc import market_access, obligation, oms, session_access
from lc.events import OrderType, seal_order_event
from lc.lifecycle import LifecycleRegister
from lc.market_access import MarketAccessDecision


def night_decision(  # noqa: PLR0913 - independent controls varied explicitly
    *,
    price: Decimal = Decimal(100),
    caller_reference: Decimal = Decimal(100),
    account: str = "SYN-NIGHT-QSR",
    kind: OrderType = OrderType.LIMIT,
    instant: str = "2026-12-06T21:05:00-05:00",
    issue: str = "000000000",
) -> MarketAccessDecision:
    at = datetime.fromisoformat(instant)
    release = order(
        account_id=account,
        issue=issue,
        limit_price=price,
        reference_price=caller_reference,
        submitted_at=at,
    )
    original = release.order_event
    assert original.payload.terms is not None
    terms = original.payload.terms.model_copy(
        update={"order_type": kind, "limit_price": price if kind is OrderType.LIMIT else None}
    )
    event = seal_order_event(
        event_id=original.event_id,
        lifecycle_id=original.lifecycle_id,
        parent_ids=(),
        rule_version="night-1/1",
        times=original.times,
        actor=original.actor,
        idempotency_key="SYNTHETIC-NIGHT-ORDER",
        payload=original.payload.model_copy(update={"terms": terms}),
        prior_event_digest=None,
    )
    release = release.model_copy(
        update={
            "order_event": event,
            "lifecycle_register": LifecycleRegister(lifecycle_id=event.lifecycle_id).append(event),
        }
    )
    gate = market_gate(clock=lambda: at)
    return gate.evaluate(
        release,
        limits=limits(account_credit_limits={account: Decimal(10000)}),
        capacity_input=capacity_document((account, "CUSTOMER"), as_of=at),
        locates_input=locates(),
        account_status_input=account_status(as_of=at, account_id=account),
    )


def test_overnight_market_order_is_refused_before_venue() -> None:
    decision = night_decision(kind=OrderType.MARKET)
    assert decision.disposition is Disposition.HOLD and any(
        check.code == "ORDER_TYPE_NOT_ACCEPTED_IN_SESSION"
        and "OVERNIGHT" in check.reason
        and not check.passed
        for check in decision.checks
    ), "OVERNIGHT_ORDER_TYPE"


def test_overnight_price_uses_independent_bands_not_caller_reference() -> None:
    refused = night_decision(price=Decimal(121), caller_reference=Decimal(121))
    assert refused.disposition is Disposition.HOLD and any(
        check.code == "OVERNIGHT_PRICE_BAND" and not check.passed for check in refused.checks
    ), "OVERNIGHT_PRICE_BAND"
    accepted = night_decision(price=Decimal(119), caller_reference=Decimal(1))
    assert accepted.disposition is Disposition.PASS, "OVERNIGHT_REFERENCE_INDEPENDENT"


def test_missing_owned_overnight_relationship_refuses_before_execution() -> None:
    decision = night_decision(account="SYN-NIGHT-DAY-QSR")
    assert decision.disposition is Disposition.HOLD and any(
        check.code == "OVERNIGHT_RELATIONSHIP_ABSENT" and not check.passed
        for check in decision.checks
    ), "PREVENTIVE_OVERNIGHT_RELATIONSHIP"


def test_night_before_holiday_has_no_venue_session() -> None:
    decision = night_decision(instant="2026-12-24T21:05:00-05:00")
    assert decision.disposition is Disposition.HOLD and any(
        check.code == "VENUE_SESSION" and not check.passed for check in decision.checks
    ), "VENUE_HOLIDAY_EXCLUSION"


@pytest.mark.parametrize(
    ("issue", "price", "accepted"),
    [
        ("000000000", "80", True),
        ("000000000", "120", True),
        ("000000000", "79.99", False),
        ("000000000", "120.01", False),
        ("000000001", "60", True),
        ("000000001", "147", True),
        ("000000001", "59.99", False),
        ("000000001", "147.01", False),
        ("000000002", "1.60", True),
        ("000000002", "1.61", False),
        ("000000003", "7", True),
        ("000000003", "15", True),
        ("000000003", "6.99", False),
        ("000000003", "15.01", False),
    ],
)
def test_pinned_dual_reference_leverage_and_minimum_offsets(
    issue: str, price: str, accepted: bool
) -> None:
    result = night_decision(issue=issue, price=Decimal(price))
    assert (result.disposition is Disposition.PASS) is accepted, "PINNED_OVERNIGHT_BAND_BOUNDARY"


def test_market_access_binds_the_order_event_to_its_register() -> None:
    release = order()
    altered = release.order_event.model_copy(update={"idempotency_key": "SYNTHETIC-NOT-REGISTERED"})
    release = release.model_copy(update={"order_event": altered})
    gate = market_gate(clock=lambda: datetime.fromisoformat("2026-12-06T21:05:00-05:00"))
    with pytest.raises(ValueError, match="ORDER_EVENT_NOT_SEALED_IN_REGISTER"):
        gate.evaluate(release, limits=limits(), capacity_input=None, locates_input=None)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("halt", "OVERNIGHT_REGULATORY_HALT"),
        ("wrong_time", "OVERNIGHT_REFERENCE_TIME_NOT_PINNED"),
        ("future", "OVERNIGHT_REFERENCE_FROM_FUTURE"),
    ],
)
def test_night_reference_controls_read_the_owned_source(
    change: str, reason: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = json.loads(market_data._REFERENCE_PATH.read_bytes())
    row = document["quotes"][0]
    if change == "halt":
        row["regulatory_halt"] = True
    elif change == "wrong_time":
        row["fixed_at"] = "2026-12-06T19:30:00-05:00"
    else:
        row["fixed_at"] = "2026-12-07T19:45:00-05:00"
    owned = tmp_path / "independent-reference.json"
    owned.write_text(json.dumps(document))
    monkeypatch.setattr(market_data, "_REFERENCE_PATH", owned)
    decision = night_decision()
    assert decision.disposition is Disposition.HOLD and any(
        not item.passed and (item.code == reason or reason in item.reason)
        for item in decision.checks
    ), f"NIGHT_REFERENCE_AUTHORITY:{reason}"


def test_relationship_publication_checksum_is_not_an_order_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_bytes = Path.read_bytes

    def changed(path: Path) -> bytes:
        raw = read_bytes(path)
        if path.name == "source.json" and path.parent.name == "atreides-relationships":
            document = json.loads(raw)
            document["sha256"] = "0" * 64
            return json.dumps(document).encode()
        return raw

    monkeypatch.setattr(Path, "read_bytes", changed)
    decision = night_decision()
    assert decision.disposition is Disposition.HOLD and any(
        "SESSION_PUBLICATION_CHECKSUM" in item.reason and not item.passed
        for item in decision.checks
    ), "OVERNIGHT_RELATIONSHIP_PUBLICATION_CHECKSUM"


def test_non_date_authority_gate_modules_do_not_derive_dates_from_clocks() -> None:
    modules = (market_access, session_access, obligation, oms)
    violations = [
        f"{module.__name__}:{node.lineno}"
        for module in modules
        for node in ast.walk(ast.parse(inspect.getsource(module)))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "date"
    ]
    assert not violations, f"GATE_DATE_AUTHORITY: {violations}"


def test_session_authority_uses_owned_clock_instead_of_the_order_timestamp() -> None:
    decision = night_decision()
    assert decision.session_context is not None
    assert decision.session_context.session.value == "OVERNIGHT", "VENUE_SESSION_AUTHORITY"
    assert decision.session_context.business_date.value.isoformat() == "2026-12-07", (
        "VENUE_DATE_AUTHORITY"
    )
    assert decision.session_row == "NASDAQ-OVERNIGHT-21" and decision.session_table_sha256
    assert decision.relationship_register_sha256
