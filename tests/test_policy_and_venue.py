"""M4 acceptance tests for policy authorization and independent venue facts."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from cannae_kernel.absence import Absent, Recorded
from cannae_kernel.actor import ActorKind, ActorRef
from cannae_kernel.canonical import digest
from cannae_kernel.disposition import Disposition
from cannae_kernel.ids import ActorId, EventId, LifecycleId, OrderId
from cannae_kernel.provenance import Provenance
from cannae_kernel.session import BusinessDate, MarketSession, SessionContext
from test_lifecycle import NOW, _accepted, _actor, _envelope, _event, _id, _payload

from emulators.venue import VenueEmulator, VenueOrder, VenueOutcome
from lc.events import LifecycleState, OrderTerms, OrderType, TimeInForce
from lc.lifecycle import (
    ApprovedIntentPayload,
    ChildOrder,
    EventInput,
    LifecycleRegister,
    split_parent,
    transition,
)
from lc.policy import (
    ExecutionApplication,
    ExecutionPolicy,
    ExecutionReport,
    MarketEvidenceSnapshot,
    OperatorDecision,
    apply_execution,
    evaluate_policy,
)
from lc.recommendation_profile import RecommendationRefusedError


def _policy() -> ExecutionPolicy:
    return ExecutionPolicy(
        policy_id="policy-us-treasury",
        version="1.0",
        allowed_venues=("VENUE-SYNTHETIC",),
        max_child_quantity=Decimal("100"),
        minimum_price=Decimal("90"),
        maximum_price=Decimal("110"),
        expires_at=NOW + timedelta(hours=1),
        max_evidence_age=timedelta(minutes=5),
    )


def _evidence(
    *, observed_at: datetime = NOW, price: Decimal = Decimal("100")
) -> MarketEvidenceSnapshot:
    return MarketEvidenceSnapshot(
        venue="VENUE-SYNTHETIC",
        price=price,
        observed_at=observed_at,
        provenance=Provenance.FACT_SYNTHETIC,
        eligible=True,
    )


#: The approved-intent digest the default child order is sealed under. Obligation tests name
#: the same digest in their source manifest (INST-1 Amendment 3: formation reads it from here).
#: The digest of the default sealed intent; the default child is sealed under it.
INTENT_DIGEST = digest(_envelope())


def default_terms(**changes: object) -> OrderTerms:
    """Complete sealed terms for the default child: INST-1 Amendment 3 refuses a fill without."""
    values: dict[str, object] = {
        "account_id": "ACCOUNT-1",
        "strategy_id": "STRATEGY-1",
        "issue": "91282CJL6",
        "side": "BUY",
        "order_type": OrderType.LIMIT,
        "time_in_force": TimeInForce.DAY,
        "control_price": Decimal("100"),
        "limit_price": Decimal("100"),
        "approved_intent_digest": INTENT_DIGEST,
        "policy_expires_at": NOW + timedelta(hours=1),
        "recommended": False,
    }
    values.update(changes)
    return OrderTerms.model_validate(values)


def _child_register(
    *,
    terms: OrderTerms | None = None,
    quantity: Decimal = Decimal("100"),
    unsealed: bool = False,
    intent_payload: ApprovedIntentPayload | None = None,
) -> LifecycleRegister:
    """The default child at MARKET_ACCESS_PASSED; ``unsealed`` records it with no terms."""
    terms = None if unsealed else (terms if terms is not None else default_terms())
    register = split_parent(
        _accepted(intent_payload),
        actor=_actor(),
        children=(
            ChildOrder(
                order_id=OrderId(_id("ord_", 11)),
                quantity=quantity,
                event=_event(13),
                terms=terms,
            ),
        ),
    ).journal
    return transition(
        register,
        order_id=OrderId(_id("ord_", 11)),
        target=LifecycleState.MARKET_ACCESS_PASSED,
        reason="pre-trade controls passed",
        actor=_actor(),
        event=_event(14),
    )


def _venue_order() -> VenueOrder:
    payload = _payload()
    return VenueOrder(
        lifecycle_id=LifecycleId(_id("lif_", 3)),
        order_id=OrderId(_id("ord_", 11)),
        intent_id=payload.intent_id,
        intent_digest=digest(payload),
        quantity=Decimal("100"),
        limit_price=Decimal("100"),
        policy_expires_at=NOW + timedelta(hours=1),
        session=SessionContext(
            session=MarketSession.REGULAR,
            business_date=BusinessDate(
                value=date(2026, 9, 23), calendar="SIFMA-US", established_by="scenario"
            ),
        ),
    )


def test_stale_market_evidence_holds_the_gate() -> None:
    decision = evaluate_policy(
        _policy(),
        child_quantity=Decimal("100"),
        evidence=_evidence(observed_at=NOW - timedelta(minutes=6)),
        processing_time=NOW,
    )
    assert decision.disposition is Disposition.HOLD
    assert isinstance(decision.policy, Absent)
    assert "stale" in decision.reason


def test_in_bounds_policy_is_a_deterministic_pass() -> None:
    decision = evaluate_policy(
        _policy(),
        child_quantity=Decimal("100"),
        evidence=_evidence(),
        processing_time=NOW,
    )
    assert decision.disposition is Disposition.PASS
    assert decision.provenance is Provenance.POLICY_RESULT


def test_out_of_bounds_requires_a_human_operator_decision() -> None:
    held = evaluate_policy(
        _policy(),
        child_quantity=Decimal("101"),
        evidence=_evidence(),
        processing_time=NOW,
    )
    operator = OperatorDecision(
        approved=True,
        decided_by=ActorRef(
            actor_id=ActorId(_id("act_", 9)),
            actor_kind=ActorKind.HUMAN,
            role="CAOM-001 operator",
            entitlement_refs=("EXECUTION_POLICY_OVERRIDE",),
            authenticated=True,
        ),
        provenance=Provenance.HUMAN_JUDGMENT,
        reason="operator approved the named bounded exception",
    )
    passed = evaluate_policy(
        _policy(),
        child_quantity=Decimal("101"),
        evidence=_evidence(),
        processing_time=NOW,
        operator_decision=operator,
    )
    assert held.disposition is Disposition.HOLD
    assert passed.disposition is Disposition.PASS
    assert passed.provenance is Provenance.HUMAN_JUDGMENT


def test_emulator_is_deterministic_and_can_report_every_unhappy_outcome() -> None:
    emulator = VenueEmulator(seed=7)
    order = _venue_order()
    for outcome in (
        VenueOutcome.PARTIAL_FILL,
        VenueOutcome.LATE_FILL,
        VenueOutcome.OVERFILL,
    ):
        first = emulator.execute(order, outcome=outcome, event_time=NOW)
        second = emulator.execute(order, outcome=outcome, event_time=NOW)
        assert first == second
        assert isinstance(first.event, Recorded)
        assert first.event.value.provenance is Provenance.FACT_SYNTHETIC


def test_no_fill_is_explicit_absence_not_a_convenient_execution_fact() -> None:
    result = VenueEmulator(seed=7).execute(
        _venue_order(), outcome=VenueOutcome.NO_FILL, event_time=NOW
    )
    assert isinstance(result.event, Absent)
    assert isinstance(result.report, Absent)
    assert "no execution event" in result.event.reason


def test_register_refuses_overfill_without_absorbing_it() -> None:
    register = _child_register()
    result = VenueEmulator(seed=7).execute(
        _venue_order(), outcome=VenueOutcome.OVERFILL, event_time=NOW
    )
    assert isinstance(result.event, Recorded) and isinstance(result.report, Recorded)
    report = ExecutionReport.model_validate(result.report.value.model_dump(mode="python"))
    before = register.canonical_bytes()
    applied = apply_execution(
        register,
        result.event.value,
        report,
        actor=_actor(),
        event=EventInput(
            event_id=EventId(_id("evt_", 20)),
            times=result.event.value.times,
            idempotency_key="execution-20",
        ),
    )
    assert applied.disposition is Disposition.HOLD
    assert "exceeds remaining" in applied.reason
    assert applied.journal.canonical_bytes() == before


def test_execution_cannot_bypass_market_access() -> None:
    register = split_parent(
        _accepted(),
        actor=_actor(),
        children=(
            ChildOrder(
                order_id=OrderId(_id("ord_", 11)),
                quantity=Decimal("100"),
                event=_event(13),
                terms=default_terms(),
            ),
        ),
    ).journal
    result = VenueEmulator(seed=7).execute(
        _venue_order(), outcome=VenueOutcome.FILL, event_time=NOW
    )
    assert isinstance(result.event, Recorded) and isinstance(result.report, Recorded)
    report = ExecutionReport.model_validate(result.report.value.model_dump(mode="python"))
    before = register.canonical_bytes()
    applied = apply_execution(
        register,
        result.event.value,
        report,
        actor=_actor(),
        event=_event(20),
    )
    assert applied.disposition is Disposition.HOLD
    assert applied.reason == "execution refused because market access has not passed"
    assert applied.journal.canonical_bytes() == before


def _terms(**changes: object) -> OrderTerms:
    values: dict[str, object] = {
        "account_id": "SYN-CUSTOMER-1",
        "strategy_id": "INST-1",
        "issue": "91282CJL6",
        "side": "BUY",
        "order_type": OrderType.LIMIT,
        "time_in_force": TimeInForce.DAY,
        "control_price": Decimal(100),
        "limit_price": Decimal(100),
        "approved_intent_digest": "sha256:" + "a" * 64,
        "quantity_basis": "QUANTITY",
        "policy_expires_at": NOW + timedelta(hours=1),
        "recommended": False,
    }
    values.update(changes)
    return OrderTerms.model_validate(values)


def _application(
    *, terms: OrderTerms, price: Decimal, event_time: datetime = NOW
) -> ExecutionApplication:
    result = VenueEmulator(seed=7).execute(
        _venue_order(), outcome=VenueOutcome.FILL, event_time=event_time
    )
    assert isinstance(result.event, Recorded) and isinstance(result.report, Recorded)
    report = ExecutionReport.model_validate(
        result.report.value.model_dump(mode="python")
    ).model_copy(update={"price": price})
    execution = result.event.value.model_copy(update={"payload_digest": digest(report)})
    return apply_execution(
        _child_register(terms=terms), execution, report, actor=_actor(), event=_event(20)
    )


@pytest.mark.parametrize(
    ("side", "limit", "fill"),
    [("BUY", Decimal(100), Decimal("100.01")), ("SELL", Decimal(100), Decimal("99.99"))],
)
def test_fill_outside_sealed_limit_is_refused(side: str, limit: Decimal, fill: Decimal) -> None:
    outcome = _application(
        terms=_terms(side=side, control_price=limit, limit_price=limit), price=fill
    )
    assert outcome.disposition is Disposition.HOLD
    assert outcome.reason.startswith("FILL_OUTSIDE_LIMIT")


def test_fill_at_limit_still_passes() -> None:
    assert _application(terms=_terms(), price=Decimal(100)).disposition is Disposition.PASS


def test_fill_after_authority_expiry_is_refused() -> None:
    outcome = _application(
        terms=_terms(policy_expires_at=NOW - timedelta(seconds=1)),
        price=Decimal(100),
        event_time=NOW,
    )
    assert outcome.reason.startswith("POLICY_EXPIRED")


# INST-1 Amendment 3, V6: execution controls fail closed. Before WP1b, the limit, expiry,
# notional and session checks ran only when terms were present, so these fills passed.


def _fill(register: LifecycleRegister, price: Decimal) -> ExecutionApplication:
    result = VenueEmulator(seed=7).execute(
        _venue_order(), outcome=VenueOutcome.FILL, event_time=NOW
    )
    assert isinstance(result.event, Recorded) and isinstance(result.report, Recorded)
    report = ExecutionReport.model_validate(
        result.report.value.model_dump(mode="python")
    ).model_copy(update={"price": price})
    execution = result.event.value.model_copy(update={"payload_digest": digest(report)})
    return apply_execution(register, execution, report, actor=_actor(), event=_event(20))


def test_v6_an_order_without_sealed_terms_is_refused_at_split() -> None:
    with pytest.raises(RecommendationRefusedError, match="RECOMMENDATION_ORDER_TERMS_MISSING"):
        _child_register(unsealed=True)


def test_v6_terms_without_a_policy_expiry_hold() -> None:
    outcome = _fill(_child_register(terms=_terms(policy_expires_at=None)), Decimal(100))
    assert outcome.disposition is Disposition.HOLD
    assert outcome.reason.startswith("POLICY_EXPIRY_ABSENT")


def test_v6_the_unsealed_refusal_appends_no_child() -> None:
    outcome = _accepted()
    before = outcome.journal.canonical_bytes()
    with pytest.raises(RecommendationRefusedError, match="RECOMMENDATION_ORDER_TERMS_MISSING"):
        split_parent(
            outcome,
            actor=_actor(),
            children=(
                ChildOrder(
                    order_id=OrderId(_id("ord_", 11)),
                    quantity=Decimal("100"),
                    event=_event(13),
                ),
            ),
        )
    assert outcome.journal.canonical_bytes() == before


def test_notional_basis_is_binding_but_quantity_estimate_is_not() -> None:
    held = _application(
        terms=_terms(quantity_basis="NOTIONAL", approved_notional=Decimal("9999")),
        price=Decimal(100),
    )
    passed = _application(
        terms=_terms(quantity_basis="QUANTITY", approved_notional=None),
        price=Decimal(100),
    )
    assert held.reason.startswith("APPROVED_NOTIONAL_EXCEEDED")
    assert passed.disposition is Disposition.PASS


def test_closed_session_refuses_execution() -> None:
    outcome = _application(terms=_terms(session_activity_permitted=False), price=Decimal(100))
    assert outcome.reason.startswith("SESSION_CLOSED")


def test_venue_states_night_date_independently_of_order_context() -> None:

    order = _venue_order()
    venue = VenueEmulator(seed=901).execute(
        order,
        outcome=VenueOutcome.FILL,
        event_time=datetime.fromisoformat("2026-12-06T21:05:00-05:00").astimezone(UTC),
    )
    assert isinstance(venue.event, Recorded) and isinstance(venue.report, Recorded)
    assert venue.event.value.session.business_date.value == date(2026, 12, 7), (
        "VENUE_DATE_AUTHORITY must ignore the order caller's date"
    )
    assert venue.report.value.trade_date == date(2026, 12, 7)
    assert venue.report.value.session is MarketSession.OVERNIGHT
    assert venue.report.value.session_row == "NASDAQ-OVERNIGHT-21"
    assert venue.report.value.session_table_sha256
    assert venue.event.value.session != order.session


def test_conflicting_venue_report_and_event_dates_hold_without_correction() -> None:
    venue = VenueEmulator(seed=902).execute(
        _venue_order(), outcome=VenueOutcome.FILL, event_time=NOW
    )
    assert isinstance(venue.event, Recorded) and isinstance(venue.report, Recorded)
    report = ExecutionReport.model_validate(
        venue.report.value.model_dump(mode="python")
    ).model_copy(update={"trade_date": date(2026, 9, 24)})
    execution = venue.event.value.model_copy(update={"payload_digest": digest(report)})
    applied = apply_execution(
        _child_register(), execution, report, actor=_actor(), event=_event(904)
    )
    assert (
        applied.disposition is Disposition.HOLD and "VENUE_DATE_SESSION_CONFLICT" in applied.reason
    ), "VENUE_DATE_SESSION_CONFLICT must refuse disagreeing authority statements"
    assert hasattr(applied, "date_break") and applied.date_break is not None, (
        "VENUE_DATE_BREAK must have an owned record"
    )
    assert applied.date_break.owner and applied.date_break.resolution == "OPEN", (
        "VENUE_DATE_BREAK_OWNER"
    )
    assert applied.date_break.report_trade_date == date(2026, 9, 24)
    assert applied.date_break.event_trade_date == execution.session.business_date.value


@pytest.mark.parametrize(
    "instant",
    [
        "2026-12-06T20:59:59-05:00",
        "2026-12-07T20:00:00-05:00",
        "2026-12-24T21:05:00-05:00",
        "2026-12-11T21:05:00-05:00",
    ],
)
def test_venue_refuses_closed_or_nonbusiness_night(instant: str) -> None:
    with pytest.raises(ValueError, match="SESSION_CLOSED"):
        VenueEmulator(seed=905).stated_session(datetime.fromisoformat(instant))


@pytest.mark.parametrize(
    ("instant", "expected", "row"),
    [
        ("2026-12-06T21:00:00-05:00", MarketSession.OVERNIGHT, "NASDAQ-OVERNIGHT-21"),
        ("2026-12-07T00:00:00-05:00", MarketSession.OVERNIGHT, "NASDAQ-OVERNIGHT-00"),
        ("2026-12-07T04:00:00-05:00", MarketSession.PRE_MARKET, "NASDAQ-PRE_MARKET-04"),
        ("2026-12-07T09:30:00-05:00", MarketSession.REGULAR, "NASDAQ-REGULAR-09"),
        ("2026-12-07T16:00:00-05:00", MarketSession.POST_MARKET, "NASDAQ-POST_MARKET-16"),
    ],
)
def test_venue_boundaries_use_half_open_pinned_rows(
    instant: str, expected: MarketSession, row: str
) -> None:
    context, used = VenueEmulator(seed=906).stated_session(datetime.fromisoformat(instant))
    assert (context.session, used) == (expected, row), "VENUE_SESSION_BOUNDARY"
    assert context.business_date.value == date(2026, 12, 7), "VENUE_DATE_AUTHORITY"


def test_edgx_early_close_is_stated_from_its_pinned_rows() -> None:
    venue = VenueEmulator(seed=1, venue_family="CBOE_EDGX")
    try:
        regular, row = venue.stated_session(datetime(2026, 11, 27, 17, tzinfo=UTC))
        post, post_row = venue.stated_session(datetime(2026, 11, 27, 18, tzinfo=UTC))
    except ValueError as error:
        pytest.fail(f"EDGX_VENUE_EARLY_CLOSE: {error}")
    assert regular.session is MarketSession.REGULAR and row.endswith("EARLY"), (
        "EDGX_REGULAR_EARLY_ROW"
    )
    assert post.session is MarketSession.POST_MARKET and post_row.endswith("EARLY"), (
        "EDGX_POST_EARLY_ROW"
    )
    with pytest.raises(ValueError, match="SESSION_CLOSED"):
        venue.stated_session(datetime(2026, 11, 27, 22, tzinfo=UTC))


def test_edgx_historical_clock_uses_only_the_pinned_common_interval() -> None:
    venue = VenueEmulator(seed=1, venue_family="CBOE_EDGX")
    statement, row = venue.stated_session(datetime(2019, 9, 17, 14, 30, tzinfo=UTC))
    assert statement.session is MarketSession.REGULAR and row.endswith("COMMON"), (
        "EDGX_COMMON_INTERVAL"
    )
    with pytest.raises(ValueError, match="SESSION_CLOSED"):
        venue.stated_session(datetime(2019, 9, 17, 18, tzinfo=UTC))
