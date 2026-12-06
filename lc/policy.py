"""Deterministic execution-policy gate and execution-event consumer."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal, Self

from cannae_kernel.absence import AbsenceKind, Absent, Recorded
from cannae_kernel.actor import ActorKind, ActorRef
from cannae_kernel.canonical import digest
from cannae_kernel.disposition import Disposition
from cannae_kernel.envelopes import ExecutionEvent
from cannae_kernel.ids import IntentId, OrderId
from cannae_kernel.provenance import Provenance
from cannae_kernel.session import MarketSession
from pydantic import BaseModel, ConfigDict, Field, model_validator

from lc.events import LifecycleState, TimeInForce
from lc.lifecycle import EventInput, LifecycleRegister, _transition_with_terms, replay, transition

__all__ = [
    "CounterfactualExecutionPolicy",
    "ExecutionApplication",
    "ExecutionPolicy",
    "ExecutionReport",
    "GateDecision",
    "MarketEvidenceSnapshot",
    "OperatorDecision",
    "apply_execution",
    "evaluate_policy",
    "execution_recorded_reason",
]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class ExecutionPolicy(_Record):
    policy_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    allowed_venues: tuple[str, ...]
    max_child_quantity: Decimal = Field(gt=0)
    minimum_price: Decimal = Field(gt=0)
    maximum_price: Decimal = Field(gt=0)
    expires_at: datetime
    max_evidence_age: timedelta

    @model_validator(mode="after")
    def _bounds_are_coherent(self) -> Self:
        if not self.allowed_venues or any(not venue for venue in self.allowed_venues):
            raise ValueError("policy must name at least one venue")
        if self.minimum_price > self.maximum_price:
            raise ValueError("minimum_price cannot exceed maximum_price")
        if self.expires_at.tzinfo is None:
            raise ValueError("expires_at must be timezone-aware")
        if self.max_evidence_age <= timedelta(0):
            raise ValueError("max_evidence_age must be positive")
        return self


class CounterfactualExecutionPolicy(_Record):
    """A versioned BB1 ranking rule; it observes no emulator implementation."""

    policy_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    objective: Literal["PRICE_ONLY", "SETTLEMENT_AWARE"]


class MarketEvidenceSnapshot(_Record):
    venue: str = Field(min_length=1)
    price: Decimal = Field(gt=0)
    observed_at: datetime
    provenance: Literal[Provenance.FACT_EXTERNAL, Provenance.FACT_SYNTHETIC]
    eligible: bool


class OperatorDecision(_Record):
    approved: bool
    decided_by: ActorRef
    provenance: Literal[Provenance.HUMAN_JUDGMENT]
    reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def _a_human_makes_the_human_decision(self) -> Self:
        if self.decided_by.actor_kind is not ActorKind.HUMAN:
            raise ValueError("an operator decision requires a HUMAN actor")
        return self


class GateDecision(_Record):
    disposition: Disposition
    policy: Recorded[ExecutionPolicy] | Absent
    reason: str = Field(min_length=1)
    provenance: Provenance


def evaluate_policy(
    policy: ExecutionPolicy,
    *,
    child_quantity: Decimal,
    evidence: MarketEvidenceSnapshot,
    processing_time: datetime,
    operator_decision: OperatorDecision | None = None,
) -> GateDecision:
    """Authorize policy data, never a hard-coded strategy branch."""
    failures = []
    if processing_time.tzinfo is None:
        failures.append("processing_time is not timezone-aware")
    elif processing_time > policy.expires_at:
        failures.append("execution policy expired")
    if processing_time - evidence.observed_at > policy.max_evidence_age:
        failures.append("market evidence is stale")
    if not evidence.eligible:
        failures.append("market evidence marks the venue ineligible")
    if evidence.venue not in policy.allowed_venues:
        failures.append("venue is outside the policy")

    outside_bounds = (
        child_quantity > policy.max_child_quantity
        or evidence.price < policy.minimum_price
        or evidence.price > policy.maximum_price
    )
    if outside_bounds and not (operator_decision and operator_decision.approved):
        failures.append("outside pre-authorized bounds without a CAOM-001 operator decision")

    if failures:
        reason = "; ".join(failures)
        return GateDecision(
            disposition=Disposition.HOLD,
            policy=Absent(kind=AbsenceKind.NOTHING_RECORDED, reason=reason),
            reason=reason,
            provenance=Provenance.POLICY_RESULT,
        )
    provenance = Provenance.HUMAN_JUDGMENT if outside_bounds else Provenance.POLICY_RESULT
    return GateDecision(
        disposition=Disposition.PASS,
        policy=Recorded[ExecutionPolicy](value=policy),
        reason=(
            operator_decision.reason
            if outside_bounds and operator_decision is not None
            else "evidence and child order are within the named policy bounds"
        ),
        provenance=provenance,
    )


class ExecutionReport(_Record):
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


class ExecutionDateBreak(_Record):
    execution_id: str
    report_trade_date: date | None
    event_trade_date: date
    report_session: MarketSession | None
    event_session: MarketSession
    owner: str = "SYNTHETIC_EXECUTION_OPERATIONS"
    resolution: Literal["OPEN"] = "OPEN"


class ExecutionApplication(_Record):
    journal: LifecycleRegister
    disposition: Disposition
    reason: str = Field(min_length=1)
    date_break: ExecutionDateBreak | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


def execution_recorded_reason(execution_id: str) -> str:
    """The reason sealed on an executed order event. One definition, read by the export."""

    return f"venue execution {execution_id} recorded"


def apply_execution(  # noqa: PLR0911, PLR0912, PLR0913 - every outcome is explicit
    register: LifecycleRegister,
    execution: ExecutionEvent,
    report: ExecutionReport,
    *,
    actor: ActorRef,
    event: EventInput,
    remainder_event: EventInput | None = None,
) -> ExecutionApplication:
    """Receive a venue fact and refuse an overfill without absorbing it."""
    if execution.lifecycle_id != register.lifecycle_id:
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="execution lifecycle does not match the register",
        )
    if execution.payload_digest != digest(report):
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="execution payload digest mismatch",
        )
    if (
        report.trade_date is not None and report.trade_date != execution.session.business_date.value
    ) or (report.session is not None and report.session is not execution.session.session):
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="VENUE_DATE_SESSION_CONFLICT: execution and report statements disagree",
            date_break=ExecutionDateBreak(
                execution_id=report.execution_id,
                report_trade_date=report.trade_date,
                event_trade_date=execution.session.business_date.value,
                report_session=report.session,
                event_session=execution.session.session,
            ),
        )
    snapshot = replay(register.events)
    order = snapshot.orders[report.order_id]
    if report.outcome == "OVERFILL":
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason=(
                "venue classified the report as OVERFILL; quantity exceeds "
                "remaining and was not recorded"
            ),
        )
    if report.outcome == "LATE_FILL":
        exception_journal = transition(
            register,
            order_id=report.order_id,
            target=LifecycleState.EXCEPTION_OPEN,
            reason=f"late fill {report.execution_id} reported by venue",
            actor=actor,
            event=event,
        )
        return ExecutionApplication(
            journal=exception_journal,
            disposition=Disposition.HOLD,
            reason="venue LATE_FILL opened an exception without adding quantity",
        )
    if order.state in {LifecycleState.CANCELLED, LifecycleState.EXPIRED}:
        exception_journal = transition(
            register,
            order_id=report.order_id,
            target=LifecycleState.EXCEPTION_OPEN,
            reason=f"late fill {report.execution_id} received after {order.state.value}",
            actor=actor,
            event=event,
        )
        return ExecutionApplication(
            journal=exception_journal,
            disposition=Disposition.HOLD,
            reason=f"late fill after {order.state.value} opened an exception",
        )
    if order.state not in {
        LifecycleState.MARKET_ACCESS_PASSED,
        LifecycleState.PARTIALLY_EXECUTED,
    }:
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="execution refused because market access has not passed",
        )
    terms = order.terms
    # INST-1 Amendment 3 (V6): every control below needs the sealed terms. Without them,
    # or without the authority's expiry, the execution HOLDs instead of skipping checks.
    if terms is None:
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="TERMS_ABSENT: the order carries no sealed terms to control the fill against",
        )
    if terms.policy_expires_at is None:
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="POLICY_EXPIRY_ABSENT: the sealed authority states no expiry",
        )
    if not terms.session_activity_permitted:
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="SESSION_CLOSED: the named session does not permit execution activity",
        )
    if execution.times.event_time > terms.policy_expires_at:
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="POLICY_EXPIRED: fill occurred after policy_expires_at",
        )
    if terms.limit_price is not None:
        outside_limit = (terms.side == "BUY" and report.price > terms.limit_price) or (
            terms.side == "SELL" and report.price < terms.limit_price
        )
        if outside_limit:
            return ExecutionApplication(
                journal=register,
                disposition=Disposition.HOLD,
                reason="FILL_OUTSIDE_LIMIT: venue price violates the sealed limit",
            )
    consideration = report.quantity * report.price
    if (
        terms.quantity_basis == "NOTIONAL"
        and terms.approved_notional is not None
        and order.executed_consideration + consideration > terms.approved_notional
    ):
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="APPROVED_NOTIONAL_EXCEEDED: cumulative consideration exceeds authority",
        )
    # Quantity-denominated intent notional is an estimate, not a binding cap (Aureon contract).
    remaining = order.quantity - order.executed_quantity
    if report.quantity > remaining:
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason=f"execution quantity {report.quantity} exceeds remaining quantity {remaining}",
        )
    time_in_force = order.terms.time_in_force if order.terms is not None else None
    if time_in_force is TimeInForce.FILL_OR_KILL and report.quantity != remaining:
        cancelled = transition(
            register,
            order_id=report.order_id,
            target=LifecycleState.CANCELLED,
            reason=f"FOK execution {report.execution_id} refused because it was not a full fill",
            actor=actor,
            event=event,
        )
        return ExecutionApplication(
            journal=cancelled,
            disposition=Disposition.HOLD,
            reason="FOK partial fill refused and order cancelled without recording execution",
        )
    if (
        time_in_force is TimeInForce.IMMEDIATE_OR_CANCEL
        and report.quantity != remaining
        and remainder_event is None
    ):
        return ExecutionApplication(
            journal=register,
            disposition=Disposition.HOLD,
            reason="IOC partial fill requires a distinct event to cancel the remainder",
        )
    target = (
        LifecycleState.EXECUTED
        if report.quantity == remaining
        else LifecycleState.PARTIALLY_EXECUTED
    )
    updated = _transition_with_terms(
        register,
        order_id=report.order_id,
        target=target,
        reason=execution_recorded_reason(report.execution_id),
        actor=actor,
        event=event,
        quantity=report.quantity,
        consideration=consideration,
        execution=execution,
    )
    if (
        time_in_force is TimeInForce.IMMEDIATE_OR_CANCEL
        and target is LifecycleState.PARTIALLY_EXECUTED
    ):
        assert remainder_event is not None  # guarded above; narrows the event type
        updated = transition(
            updated,
            order_id=report.order_id,
            target=LifecycleState.CANCELLED,
            reason=f"IOC execution {report.execution_id} recorded; unfilled remainder cancelled",
            actor=actor,
            event=remainder_event,
        )
        return ExecutionApplication(
            journal=updated,
            disposition=Disposition.PASS,
            reason="IOC partial execution recorded and unfilled remainder cancelled",
        )
    return ExecutionApplication(
        journal=updated,
        disposition=Disposition.PASS,
        reason="execution recorded without exceeding remaining quantity",
    )
