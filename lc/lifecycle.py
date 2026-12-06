"""Deterministic, append-only L.C. order lifecycle register."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal, Self

from cannae_kernel.absence import Recorded, require_recorded
from cannae_kernel.actor import ActorRef
from cannae_kernel.canonical import canonical_bytes_of, digest, digest_bytes
from cannae_kernel.clocks import EventTimes
from cannae_kernel.disposition import Disposition
from cannae_kernel.envelopes import ApprovedIntentEnvelope, ExecutionEvent
from cannae_kernel.events import verify
from cannae_kernel.ids import ActorId, EventId, IntentId, LifecycleId, OrderId
from cannae_kernel.session import SessionContext
from pydantic import BaseModel, ConfigDict, Field, model_validator

from lc.approval_attestation import verify_approval_attestation
from lc.events import LifecycleState, OrderEvent, OrderEventPayload, OrderTerms, seal_order_event
from lc.recommendation_profile import (
    RecommendationProfileResolver,
    RecommendationRefusal,
    RecommendationRefusedError,
    enforce_recommendation_profile,
)

__all__ = [
    "ApprovedIntentPayload",
    "AuthorityManifest",
    "ChildOrder",
    "EventInput",
    "IntentOutcome",
    "IntentRefused",
    "LifecycleRegister",
    "OrderSide",
    "PolicyManifest",
    "RegisterSnapshot",
    "accept_intent",
    "activate_parent",
    "authorize_strategy",
    "read_approved_intent",
    "record_not_reached",
    "replay",
    "split_parent",
    "transition",
]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class PolicyManifest(_Record):
    policy_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    bounds_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    enabled: bool


class AuthorityManifest(_Record):
    authority_id: ActorId
    policy_manifest_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    authorized: bool


class ApprovedIntentPayload(_Record):
    """L.C.'s verified reading of the Aureon-owned intent payload."""

    intent_id: IntentId
    instrument_id: str = Field(min_length=1)
    side: OrderSide
    quantity: Decimal = Field(gt=0)
    policy_manifest: PolicyManifest
    authority_manifest: AuthorityManifest
    allocation_accounts: tuple[str, ...]
    source_event_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _allocation_intent_is_explicit(self) -> Self:
        if not self.allocation_accounts or any(not account for account in self.allocation_accounts):
            raise ValueError("allocation intent must name at least one non-empty account")
        if len(set(self.allocation_accounts)) != len(self.allocation_accounts):
            raise ValueError("allocation intent cannot name the same account twice")
        return self


class _AureonRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", strict=True)


class _AureonQuantityTerms(_AureonRecord):
    basis: Literal["QUANTITY", "NOTIONAL"]
    quantity: str | None


class _AureonIntentTerms(_AureonRecord):
    instrument_id: str = Field(min_length=1)
    side: OrderSide
    quantity: _AureonQuantityTerms


class _AureonPolicyManifest(_AureonRecord):
    disposition: Disposition
    policy_record_id: str = Field(min_length=1)
    rule_set_version: str = Field(min_length=1)
    rules_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class _AureonAuthorityManifest(_AureonRecord):
    quorum_met: bool
    authority_id: ActorId


class _AureonApprovedIntentPayload(_AureonRecord):
    """The Aureon-owned wire fields L.C. consumes; unrelated fields remain Aureon's."""

    schema_version: Literal["aureon.approved_intent/0.1-draft"]
    intent: _AureonIntentTerms
    policy_manifest: _AureonPolicyManifest
    authority_manifest: _AureonAuthorityManifest
    allocation_accounts: tuple[str, ...] | None


def _read_aureon_payload(
    envelope: ApprovedIntentEnvelope, payload_bytes: bytes
) -> ApprovedIntentPayload:
    wire = _AureonApprovedIntentPayload.model_validate_json(payload_bytes, strict=True)
    if wire.intent.quantity.basis != "QUANTITY" or wire.intent.quantity.quantity is None:
        raise ValueError("Aureon intent has no executable quantity for L.C.")
    if wire.allocation_accounts is None:
        raise ValueError("Aureon intent has no explicit allocation_accounts instruction")
    policy = PolicyManifest(
        policy_id=wire.policy_manifest.policy_record_id,
        version=wire.policy_manifest.rule_set_version,
        bounds_digest=wire.policy_manifest.rules_digest,
        enabled=wire.policy_manifest.disposition in {Disposition.PASS, Disposition.HOLD},
    )
    return ApprovedIntentPayload(
        intent_id=envelope.envelope_id,
        instrument_id=wire.intent.instrument_id,
        side=wire.intent.side,
        quantity=Decimal(wire.intent.quantity.quantity),
        policy_manifest=policy,
        authority_manifest=AuthorityManifest(
            authority_id=wire.authority_manifest.authority_id,
            policy_manifest_digest=digest(policy),
            authorized=wire.authority_manifest.quorum_met,
        ),
        allocation_accounts=wire.allocation_accounts,
    )


def read_approved_intent(
    envelope: ApprovedIntentEnvelope, payload_bytes: bytes
) -> ApprovedIntentPayload:
    """The sealed intent's payload, read only from bytes whose digest the envelope names.

    INST-1 Amendment 3 (V2): a later stage reads the approved side and instrument from here,
    never from a caller's string.
    """
    if digest_bytes(payload_bytes) != envelope.payload_digest:
        raise ValueError("APPROVED_INTENT_UNBOUND: the bytes are not the sealed intent payload")
    return _read_aureon_payload(envelope, payload_bytes)


class EventInput(_Record):
    event_id: EventId
    times: EventTimes
    idempotency_key: str = Field(min_length=1)


class IntentRefused(_Record):
    predicate: str = Field(min_length=1)
    evidence: str = Field(min_length=1)


class LifecycleRegister(_Record):
    lifecycle_id: LifecycleId
    events: tuple[OrderEvent, ...] = ()

    def append(self, event: OrderEvent) -> LifecycleRegister:
        if event.lifecycle_id != self.lifecycle_id:
            raise ValueError("event lifecycle_id does not match the register")
        if not verify(event):
            raise ValueError("event digest verification failed")
        expected_prior = self.events[-1].envelope_digest if self.events else None
        if event.prior_event_digest != expected_prior:
            raise ValueError("event prior digest does not extend the register")
        if any(existing.event_id == event.event_id for existing in self.events):
            raise ValueError("duplicate event_id")
        return self.model_copy(update={"events": (*self.events, event)})

    def canonical_bytes(self) -> bytes:
        return canonical_bytes_of(self)


class IntentOutcome(_Record):
    journal: LifecycleRegister
    parent_order_id: OrderId
    refusal: IntentRefused | None = None


class ChildOrder(_Record):
    order_id: OrderId
    quantity: Decimal = Field(gt=0)
    event: EventInput
    terms: OrderTerms | None = None


class OrderSnapshot(_Record):
    state: LifecycleState
    quantity: Decimal
    executed_quantity: Decimal = Decimal(0)
    executed_consideration: Decimal = Decimal(0)
    parent_order_id: OrderId | None
    terms: OrderTerms | None = None


class RegisterSnapshot(_Record):
    lifecycle_id: LifecycleId
    orders: dict[OrderId, OrderSnapshot]
    last_event_digest: str | None


def _append(  # noqa: PLR0913 - every sealed-event field remains explicit
    register: LifecycleRegister,
    *,
    event: EventInput,
    actor: ActorRef,
    order_id: OrderId,
    parent_order_id: OrderId | None,
    intent_id: IntentId,
    state: LifecycleState,
    reason: str,
    quantity: Decimal,
    rule_version: str,
    terms: OrderTerms | None = None,
    consideration: Decimal = Decimal(0),
    execution: ExecutionEvent | None = None,
    session_context: SessionContext | None = None,
    session_row: str | None = None,
) -> LifecycleRegister:
    sealed = seal_order_event(
        event_id=event.event_id,
        lifecycle_id=register.lifecycle_id,
        parent_ids=(register.events[-1].event_id,) if register.events else (),
        rule_version=rule_version,
        times=event.times,
        actor=actor,
        idempotency_key=event.idempotency_key,
        payload=OrderEventPayload(
            order_id=order_id,
            parent_order_id=parent_order_id,
            intent_id=intent_id,
            state=state,
            reason=reason,
            quantity=Recorded[Decimal](value=quantity),
            consideration=consideration,
            execution=execution,
            session_context=session_context,
            session_row=session_row,
            terms=terms,
        ),
        prior_event_digest=register.events[-1].envelope_digest if register.events else None,
    )
    return register.append(sealed)


def accept_intent(  # noqa: PLR0913 - every gate input is explicit evidence
    envelope: ApprovedIntentEnvelope,
    payload_bytes: bytes,
    *,
    parent_order_id: OrderId,
    actor: ActorRef,
    event: EventInput,
    approval_attestation: bytes | None,
    terms: OrderTerms | None = None,
    recommendation_profile_resolver: RecommendationProfileResolver | None = None,
    account_status_input: bytes | None = None,
    evaluated_at: datetime | None = None,
    profile_maximum_age_seconds: int = 300,
) -> IntentOutcome:
    """Verify exact received bytes before parsing and checking their manifests."""
    received_digest = digest_bytes(payload_bytes)
    payload = _read_aureon_payload(envelope, payload_bytes)
    approval_failure: tuple[str, str] | None = None
    if approval_attestation is None:
        approval_failure = ("approval_attestation", "signed approval attestation is required")
    else:
        try:
            verify_approval_attestation(
                approval_attestation,
                decision_digest=envelope.payload_digest,
                approver=envelope.approved_by,
                evaluated_at=event.times.processing_time,
            )
        except ValueError as exc:
            approval_failure = ("approval_attestation", str(exc))
    checks = (
        ("payload_digest", envelope.payload_digest == received_digest, "payload digest mismatch"),
        ("intent_identity", payload.intent_id == envelope.envelope_id, "intent id mismatch"),
        ("policy_enabled", payload.policy_manifest.enabled, "policy manifest is disabled"),
        (
            "authority_policy_binding",
            payload.authority_manifest.policy_manifest_digest == digest(payload.policy_manifest),
            "authority manifest does not bind this policy manifest",
        ),
        (
            "authority_identity",
            payload.authority_manifest.authority_id == envelope.approved_by.actor_id,
            "authority manifest does not name the approving actor",
        ),
        (
            "authority_authorized",
            payload.authority_manifest.authorized,
            "authority manifest records no authorization",
        ),
    )
    failed = approval_failure or next(
        ((name, evidence) for name, passed, evidence in checks if not passed), None
    )
    if failed is None and terms is not None:
        enforce_recommendation_profile(
            terms,
            resolver=recommendation_profile_resolver,
            evaluated_at=evaluated_at,
            account_status_input=account_status_input,
            profile_maximum_age_seconds=profile_maximum_age_seconds,
        )
    state = LifecycleState.REFUSED if failed else LifecycleState.INTENT_ACCEPTED
    reason = failed[1] if failed else "payload, policy manifest and authority manifest verified"
    register = _append(
        LifecycleRegister(lifecycle_id=envelope.lifecycle_id),
        event=event,
        actor=actor,
        order_id=parent_order_id,
        parent_order_id=None,
        intent_id=envelope.envelope_id,
        state=state,
        reason=reason,
        quantity=payload.quantity,
        rule_version="lc-m3-intent/1.0",
        terms=terms,
    )
    refusal = IntentRefused(predicate=failed[0], evidence=failed[1]) if failed else None
    return IntentOutcome(journal=register, parent_order_id=parent_order_id, refusal=refusal)


def authorize_strategy(
    outcome: IntentOutcome, *, actor: ActorRef, event: EventInput
) -> IntentOutcome:
    accepted = outcome.journal.events[-1].payload
    if accepted.state is not LifecycleState.INTENT_ACCEPTED:
        register = _append(
            outcome.journal,
            event=event,
            actor=actor,
            order_id=outcome.parent_order_id,
            parent_order_id=None,
            intent_id=accepted.intent_id,
            state=LifecycleState.NOT_REACHED,
            reason=f"STRATEGY_AUTHORIZED not reached from {accepted.state.value}",
            quantity=require_recorded(accepted.quantity),
            rule_version="lc-m3-strategy/1.0",
        )
        return outcome.model_copy(update={"journal": register})
    register = _append(
        outcome.journal,
        event=event,
        actor=actor,
        order_id=outcome.parent_order_id,
        parent_order_id=None,
        intent_id=accepted.intent_id,
        state=LifecycleState.STRATEGY_AUTHORIZED,
        reason="named policy manifest is authorized",
        quantity=require_recorded(accepted.quantity),
        rule_version="lc-m3-strategy/1.0",
    )
    return outcome.model_copy(update={"journal": register})


def activate_parent(outcome: IntentOutcome, *, actor: ActorRef, event: EventInput) -> IntentOutcome:
    current = outcome.journal.events[-1].payload
    if current.state is not LifecycleState.STRATEGY_AUTHORIZED:
        register = _append(
            outcome.journal,
            event=event,
            actor=actor,
            order_id=outcome.parent_order_id,
            parent_order_id=None,
            intent_id=current.intent_id,
            state=LifecycleState.NOT_REACHED,
            reason=f"PARENT_ACTIVE not reached from {current.state.value}",
            quantity=require_recorded(current.quantity),
            rule_version="lc-m3-lifecycle/1.0",
        )
        return outcome.model_copy(update={"journal": register})
    return outcome.model_copy(
        update={
            "journal": _append(
                outcome.journal,
                event=event,
                actor=actor,
                order_id=outcome.parent_order_id,
                parent_order_id=None,
                intent_id=current.intent_id,
                state=LifecycleState.PARENT_ACTIVE,
                reason="authorized strategy activated parent order",
                quantity=require_recorded(current.quantity),
                rule_version="lc-m3-lifecycle/1.0",
            )
        }
    )


def split_parent(  # noqa: PLR0913 - every gate input is explicit evidence
    outcome: IntentOutcome,
    *,
    actor: ActorRef,
    children: tuple[ChildOrder, ...],
    recommendation_profile_resolver: RecommendationProfileResolver | None = None,
    evaluated_at: datetime | None = None,
    account_status_input: bytes | None = None,
    profile_maximum_age_seconds: int = 300,
) -> IntentOutcome:
    """Record a conserved parent-to-child split, or refuse before appending anything."""
    if outcome.refusal is not None:
        return outcome
    parent = outcome.journal.events[-1].payload
    if parent.state is not LifecycleState.PARENT_ACTIVE:
        raise ValueError("parent must be active before it can be split")
    if sum((child.quantity for child in children), Decimal(0)) != require_recorded(parent.quantity):
        raise ValueError("child quantity must equal parent quantity")
    if len({child.order_id for child in children}) != len(children):
        raise ValueError("child order identifiers must be unique")
    for child in children:
        if child.terms is None:
            raise RecommendationRefusedError(RecommendationRefusal.ORDER_TERMS_MISSING)
        enforce_recommendation_profile(
            child.terms,
            resolver=recommendation_profile_resolver,
            evaluated_at=evaluated_at,
            account_status_input=account_status_input,
            profile_maximum_age_seconds=profile_maximum_age_seconds,
        )
    register = outcome.journal
    for child in children:
        register = _append(
            register,
            event=child.event,
            actor=actor,
            order_id=child.order_id,
            parent_order_id=outcome.parent_order_id,
            intent_id=parent.intent_id,
            state=LifecycleState.PARENT_ACTIVE,
            reason="child order activated from conserved parent split",
            quantity=child.quantity,
            rule_version="lc-m3-split/1.0",
            terms=child.terms,
        )
    return outcome.model_copy(update={"journal": register})


_ALLOWED = {
    LifecycleState.PARENT_ACTIVE: {
        LifecycleState.MARKET_ACCESS_PASSED,
        LifecycleState.MARKET_ACCESS_REFUSED,
        LifecycleState.CANCELLED,
        LifecycleState.REPLACED,
        LifecycleState.EXPIRED,
    },
    LifecycleState.MARKET_ACCESS_PASSED: {
        LifecycleState.PARTIALLY_EXECUTED,
        LifecycleState.EXECUTED,
        LifecycleState.CANCELLED,
        LifecycleState.REPLACED,
        LifecycleState.EXPIRED,
    },
    LifecycleState.PARTIALLY_EXECUTED: {
        LifecycleState.PARTIALLY_EXECUTED,
        LifecycleState.EXECUTED,
        LifecycleState.CANCELLED,
        LifecycleState.REPLACED,
        LifecycleState.EXPIRED,
    },
    LifecycleState.CANCELLED: {LifecycleState.EXCEPTION_OPEN},
    LifecycleState.EXPIRED: {LifecycleState.EXCEPTION_OPEN},
    LifecycleState.REPLACED: {
        LifecycleState.MARKET_ACCESS_PASSED,
        LifecycleState.MARKET_ACCESS_REFUSED,
    },
    LifecycleState.EXECUTED: {LifecycleState.TRADE_CAPTURED},
    LifecycleState.TRADE_CAPTURED: {LifecycleState.ALLOCATED},
    LifecycleState.ALLOCATED: {LifecycleState.MATCHED, LifecycleState.EXCEPTION_OPEN},
    LifecycleState.MATCHED: {LifecycleState.AFFIRMED, LifecycleState.EXCEPTION_OPEN},
    LifecycleState.AFFIRMED: {LifecycleState.CLEARING_TRANSFORMED},
    LifecycleState.CLEARING_TRANSFORMED: {LifecycleState.OBLIGATION_READY},
    LifecycleState.OBLIGATION_READY: {LifecycleState.SETTLEMENT_CANDIDATE_READY},
    LifecycleState.SETTLEMENT_CANDIDATE_READY: {
        LifecycleState.HANDED_TO_ATREIDES,
        LifecycleState.REFUSED_BY_ATREIDES,
    },
}


def transition(  # noqa: PLR0913 - transition evidence is explicit at the call site
    register: LifecycleRegister,
    *,
    order_id: OrderId,
    target: LifecycleState,
    reason: str,
    actor: ActorRef,
    event: EventInput,
    quantity: Decimal | None = None,
    consideration: Decimal = Decimal(0),
) -> LifecycleRegister:
    return _transition_with_terms(
        register,
        order_id=order_id,
        target=target,
        reason=reason,
        actor=actor,
        event=event,
        quantity=quantity,
        consideration=consideration,
    )


def _transition_with_terms(  # noqa: PLR0913
    register: LifecycleRegister,
    *,
    order_id: OrderId,
    target: LifecycleState,
    reason: str,
    actor: ActorRef,
    event: EventInput,
    quantity: Decimal | None = None,
    replacement_terms: OrderTerms | None = None,
    consideration: Decimal = Decimal(0),
    execution: ExecutionEvent | None = None,
    session_context: SessionContext | None = None,
    session_row: str | None = None,
) -> LifecycleRegister:
    snapshot = replay(register.events)
    current = snapshot.orders[order_id]
    recorded_target = target
    recorded_reason = reason
    if target not in _ALLOWED.get(current.state, set()):
        recorded_target = LifecycleState.NOT_REACHED
        recorded_reason = f"{target.value} not reached from {current.state.value}: {reason}"
    intent_id = next(
        e.payload.intent_id for e in reversed(register.events) if e.payload.order_id == order_id
    )
    return _append(
        register,
        event=event,
        actor=actor,
        order_id=order_id,
        parent_order_id=current.parent_order_id,
        intent_id=intent_id,
        state=recorded_target,
        reason=recorded_reason,
        quantity=quantity if quantity is not None else current.quantity,
        rule_version="lc-m3-lifecycle/1.0",
        terms=replacement_terms if replacement_terms is not None else current.terms,
        consideration=consideration,
        execution=execution,
        session_context=session_context,
        session_row=session_row,
    )


def record_not_reached(  # noqa: PLR0913 - failed transition evidence stays explicit
    register: LifecycleRegister,
    *,
    order_id: OrderId,
    requested: LifecycleState,
    reason: str,
    actor: ActorRef,
    event: EventInput,
) -> LifecycleRegister:
    """Record that a named state was not reached, without pretending to enter it."""
    snapshot = replay(register.events)
    current = snapshot.orders[order_id]
    intent_id = next(
        entry.payload.intent_id
        for entry in reversed(register.events)
        if entry.payload.order_id == order_id
    )
    return _append(
        register,
        event=event,
        actor=actor,
        order_id=order_id,
        parent_order_id=current.parent_order_id,
        intent_id=intent_id,
        state=LifecycleState.NOT_REACHED,
        reason=f"{requested.value} not reached: {reason}",
        quantity=current.quantity,
        rule_version="lc-m3-lifecycle/1.0",
        terms=current.terms,
    )


def replay(events: tuple[OrderEvent, ...]) -> RegisterSnapshot:
    if not events:
        raise ValueError("cannot replay an empty journal")
    register = LifecycleRegister(lifecycle_id=events[0].lifecycle_id)
    orders: dict[OrderId, OrderSnapshot] = {}
    for event in events:
        register = register.append(event)
        payload = event.payload
        event_quantity = require_recorded(payload.quantity)
        prior = orders.get(payload.order_id)
        is_execution = payload.state in {
            LifecycleState.PARTIALLY_EXECUTED,
            LifecycleState.EXECUTED,
        }
        orders[payload.order_id] = OrderSnapshot(
            state=payload.state,
            quantity=prior.quantity if prior is not None else event_quantity,
            executed_quantity=(
                prior.executed_quantity + event_quantity
                if prior is not None and is_execution
                else (prior.executed_quantity if prior is not None else Decimal(0))
            ),
            executed_consideration=(
                prior.executed_consideration + payload.consideration
                if prior is not None and is_execution
                else (prior.executed_consideration if prior is not None else Decimal(0))
            ),
            parent_order_id=payload.parent_order_id,
            terms=payload.terms if payload.terms is not None else (prior.terms if prior else None),
        )
    return RegisterSnapshot(
        lifecycle_id=register.lifecycle_id,
        orders=orders,
        last_event_digest=register.events[-1].envelope_digest,
    )
