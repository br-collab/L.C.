"""Form frozen settlement-obligation envelopes from gross-clearing outputs.

The payload's legs follow its delivery pattern, as Atreides' acceptance parser
reads them: a payment-only or payment-versus-payment obligation has no
securities leg, a free-of-payment obligation has no cash leg, and every leg
present has exactly one expected finality. Its source manifest is one complete
family of upstream sources: an equity trade's, or a listed option premium's or
exercise's (ORDER SC-3, WP-4).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Literal, Self

from cannae_kernel.absence import Absent, Recorded
from cannae_kernel.actor import ActorRef
from cannae_kernel.canonical import canonical_bytes_of, digest
from cannae_kernel.delivery import DeliveryPattern
from cannae_kernel.disposition import Disposition
from cannae_kernel.envelopes import (
    ApprovedIntentEnvelope,
    ClearingTransformation,
    FirmSecuritiesDirection,
    ObligationAcceptanceRecord,
    SettlementObligationEnvelope,
)
from cannae_kernel.finality import FinalityType
from cannae_kernel.ids import ObligationId, OrderId
from cannae_kernel.provenance import Provenance
from cannae_kernel.session import SessionContext
from pydantic import BaseModel, ConfigDict, Field, model_validator

from lc.asset_profile import AssetProfile
from lc.clearing import GrossClearingResult, GrossTrade
from lc.events import LifecycleState, OrderTerms
from lc.institutional import (
    InstrumentReference,
    MarketProfile,
    derive_cash_from_fills,
    validate_settlement_date,
)
from lc.lifecycle import (
    ApprovedIntentPayload,
    EventInput,
    LifecycleRegister,
    OrderSnapshot,
    read_approved_intent,
    replay,
    transition,
)
from lc.market_access import AttestedInput, CapacityDocument, read_capacity_document
from lc.trade import CaptureRecord

#: Trade dates for U.S. markets are Eastern calendar dates.

__all__ = [
    "AccountRole",
    "CandidatePathDescriptor",
    "CashLeg",
    "Correction",
    "ExpectedFinality",
    "FormedObligation",
    "HandoffOutcome",
    "LegKind",
    "ObligationPayload",
    "ParticipantAccount",
    "SecuritiesLeg",
    "SourceKind",
    "SourceManifest",
    "SourceReference",
    "form_obligation",
    "gross_trade_from_capture",
    "record_atreides_handoff",
]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class SourceKind(StrEnum):
    APPROVED_INTENT = "APPROVED_INTENT"
    EXECUTION = "EXECUTION"
    TRADE_CAPTURE = "TRADE_CAPTURE"
    ALLOCATION = "ALLOCATION"
    MATCH_AFFIRMATION = "MATCH_AFFIRMATION"
    CLEARING_TRANSFORMATION = "CLEARING_TRANSFORMATION"
    OPTION_NOVATION = "OPTION_NOVATION"
    OPTION_EXERCISE = "OPTION_EXERCISE"
    OPTION_ASSIGNMENT = "OPTION_ASSIGNMENT"


#: Each complete set of upstream sources an obligation can be formed from.
_SOURCE_FAMILIES = (
    # An equity trade, through L.C.'s order lifecycle and gross clearing.
    frozenset(
        {
            SourceKind.APPROVED_INTENT,
            SourceKind.EXECUTION,
            SourceKind.TRADE_CAPTURE,
            SourceKind.ALLOCATION,
            SourceKind.MATCH_AFFIRMATION,
            SourceKind.CLEARING_TRANSFORMATION,
        }
    ),
    # A listed option premium: the side's intent and execution, and the novation.
    frozenset(
        {
            SourceKind.APPROVED_INTENT,
            SourceKind.EXECUTION,
            SourceKind.OPTION_NOVATION,
            SourceKind.CLEARING_TRANSFORMATION,
        }
    ),
    # A listed option exercise: the exercise and the assignment it was matched to.
    frozenset(
        {
            SourceKind.OPTION_EXERCISE,
            SourceKind.OPTION_ASSIGNMENT,
            SourceKind.CLEARING_TRANSFORMATION,
        }
    ),
)
#: Delivery patterns with no securities leg, and with no cash leg.
_NO_SECURITIES_LEG = frozenset({DeliveryPattern.PAYMENT_ONLY, DeliveryPattern.PVP})
_NO_CASH_LEG = frozenset({DeliveryPattern.FOP})


class SourceReference(_Record):
    kind: SourceKind
    identifier: str = Field(min_length=1)
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class SourceManifest(_Record):
    """All upstream identities and digests required to reproduce an obligation."""

    references: tuple[SourceReference, ...]

    @model_validator(mode="after")
    def _is_complete_and_unambiguous(self) -> Self:
        if frozenset(reference.kind for reference in self.references) not in _SOURCE_FAMILIES:
            raise ValueError("source manifest must contain every required upstream source kind")
        identities = {(reference.kind, reference.identifier) for reference in self.references}
        if len(identities) != len(self.references):
            raise ValueError("source manifest kind and identifier pairs must be unique")
        return self


class AccountRole(StrEnum):
    DELIVERER = "DELIVERER"
    RECEIVER = "RECEIVER"


class ParticipantAccount(_Record):
    participant_id: str = Field(min_length=1)
    account_id: str = Field(min_length=1)
    role: AccountRole


class SecuritiesLeg(_Record):
    instrument_id: str = Field(min_length=1)
    quantity: Decimal = Field(gt=0)
    delivering_account_id: str = Field(min_length=1)
    receiving_account_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _accounts_are_distinct(self) -> Self:
        if self.delivering_account_id == self.receiving_account_id:
            raise ValueError("securities leg must name distinct delivering and receiving accounts")
        return self


class CashLeg(_Record):
    principal: Decimal = Field(gt=0)
    accrued: Decimal = Field(ge=0)
    total: Decimal = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    value_date: date
    paying_account_id: str = Field(min_length=1)
    receiving_account_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _total_is_derived(self) -> Self:
        if self.total != self.principal + self.accrued:
            raise ValueError("cash total must equal principal plus accrued")
        if self.paying_account_id == self.receiving_account_id:
            raise ValueError("cash leg must name distinct paying and receiving accounts")
        return self


class CandidatePathDescriptor(_Record):
    """A possible route, not a settlement instruction or submission."""

    path_id: str = Field(min_length=1)
    rail: str = Field(min_length=1)
    securities_route: str = Field(min_length=1)
    cash_route: str = Field(min_length=1)
    delivery_pattern: DeliveryPattern


class LegKind(StrEnum):
    SECURITIES = "SECURITIES"
    CASH = "CASH"


class ExpectedFinality(_Record):
    leg: LegKind
    finality_type: FinalityType
    governing_rule_set: str = Field(min_length=1)

    @model_validator(mode="after")
    def _finality_matches_leg(self) -> Self:
        expected = {
            LegKind.SECURITIES: FinalityType.ASSET_FINAL,
            LegKind.CASH: FinalityType.CASH_FINAL,
        }
        if self.finality_type is not expected[self.leg]:
            raise ValueError("expected finality type does not match its leg")
        return self


class Correction(_Record):
    correction_id: str = Field(min_length=1)
    supersedes_payload_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    reason: str = Field(min_length=1)


class ObligationPayload(_Record):
    """L.C.-owned economics referenced by the frozen kernel envelope."""

    source_manifest: SourceManifest
    #: None exactly when the delivery pattern moves no securities.
    securities_leg: SecuritiesLeg | None
    #: None exactly when the delivery pattern moves no cash.
    cash_leg: CashLeg | None
    participants: tuple[ParticipantAccount, ...]
    delivery_pattern: DeliveryPattern
    candidate_paths: tuple[CandidatePathDescriptor, ...]
    expected_finality: tuple[ExpectedFinality, ...]
    corrections: tuple[Correction, ...]
    #: INST-1 Amendment 3: the delivering accounts' attested capacity, set exactly when the
    #: firm delivers securities. Atreides reads it here, never from a caller.
    seller_capacity: Literal["CUSTOMER", "PAB", "PROPRIETARY"] | None = None
    #: The attested account-capacity document the capacity was read from (WP1b item 4).
    account_capacity_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    #: The participant registry version this obligation was formed against.
    participant_registry_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _payload_is_complete(self) -> Self:  # noqa: PLR0912, PLR0915
        legs: set[LegKind] = set()
        required_accounts: set[str] = set()
        if (self.securities_leg is None) is not (self.delivery_pattern in _NO_SECURITIES_LEG):
            raise ValueError("the securities leg must be present exactly when securities move")
        if (self.cash_leg is None) is not (self.delivery_pattern in _NO_CASH_LEG):
            raise ValueError("the cash leg must be present exactly when cash moves")
        if self.securities_leg is not None:
            legs.add(LegKind.SECURITIES)
            required_accounts |= {
                self.securities_leg.delivering_account_id,
                self.securities_leg.receiving_account_id,
            }
        if self.cash_leg is not None:
            legs.add(LegKind.CASH)
            required_accounts |= {
                self.cash_leg.paying_account_id,
                self.cash_leg.receiving_account_id,
            }
        accounts = {participant.account_id for participant in self.participants}
        if not required_accounts.issubset(accounts):
            raise ValueError("every leg account must belong to a named participant")
        if len(accounts) != len(self.participants):
            raise ValueError("participant accounts must be unique")
        by_account = {participant.account_id: participant for participant in self.participants}
        if self.securities_leg is not None:
            deliverer = by_account[self.securities_leg.delivering_account_id]
            receiver = by_account[self.securities_leg.receiving_account_id]
            if deliverer.role is not AccountRole.DELIVERER:
                raise ValueError("PARTY_ROLE_MISMATCH: securities deliverer role")
            if receiver.role is not AccountRole.RECEIVER:
                raise ValueError("PARTY_ROLE_MISMATCH: securities receiver role")
            if deliverer.participant_id == receiver.participant_id:
                raise ValueError("PARTY_ROLE_MISMATCH: securities parties must be distinct")
        if self.cash_leg is not None:
            payer = by_account[self.cash_leg.paying_account_id]
            cash_receiver = by_account[self.cash_leg.receiving_account_id]
            if payer.role is not AccountRole.DELIVERER:
                raise ValueError("PARTY_ROLE_MISMATCH: cash payer role")
            if cash_receiver.role is not AccountRole.RECEIVER:
                raise ValueError("PARTY_ROLE_MISMATCH: cash receiver role")
            if payer.participant_id == cash_receiver.participant_id:
                raise ValueError("PARTY_ROLE_MISMATCH: cash parties must be distinct")
        if self.securities_leg is not None and self.cash_leg is not None:
            deliverer = by_account[self.securities_leg.delivering_account_id]
            receiver = by_account[self.securities_leg.receiving_account_id]
            payer = by_account[self.cash_leg.paying_account_id]
            cash_receiver = by_account[self.cash_leg.receiving_account_id]
            if deliverer.participant_id != cash_receiver.participant_id:
                raise ValueError("PARTY_ROLE_MISMATCH: deliverer must equal cash receiver")
            if receiver.participant_id != payer.participant_id:
                raise ValueError("PARTY_ROLE_MISMATCH: receiver must equal cash payer")
        if not self.candidate_paths:
            raise ValueError("at least one candidate path descriptor is required")
        if any(path.delivery_pattern is not self.delivery_pattern for path in self.candidate_paths):
            raise ValueError("candidate paths must use the obligation delivery pattern")
        if {item.leg for item in self.expected_finality} != legs:
            raise ValueError("expected finality must name each leg present exactly once")
        if len(self.expected_finality) != len(legs):
            raise ValueError("expected finality cannot duplicate a leg")
        return self

    def canonical_bytes(self) -> bytes:
        return canonical_bytes_of(self)


class FormedObligation(_Record):
    journal: LifecycleRegister
    envelope: SettlementObligationEnvelope
    payload: ObligationPayload
    asset_profile: AssetProfile


class HandoffOutcome(_Record):
    """The frozen Atreides answer and the L.C. journal state it produced."""

    journal: LifecycleRegister
    acceptance: ObligationAcceptanceRecord


def record_atreides_handoff(
    formed: FormedObligation,
    *,
    order_id: OrderId,
    acceptance: ObligationAcceptanceRecord,
    actor: ActorRef,
    event: EventInput,
) -> HandoffOutcome:
    """Record Atreides' frozen answer without restating obligation economics."""
    if acceptance.obligation_id != formed.envelope.obligation_id:
        raise ValueError("Atreides acceptance names another obligation")
    if acceptance.obligation_digest != digest(formed.envelope):
        raise ValueError("Atreides acceptance does not bind the handed-off envelope")

    accepted = acceptance.disposition is Disposition.PASS
    target = LifecycleState.HANDED_TO_ATREIDES if accepted else LifecycleState.REFUSED_BY_ATREIDES
    if isinstance(acceptance.dsor_record, Recorded):
        evidence = f"Decision System of Record reference {acceptance.dsor_record.value}"
    else:
        assert isinstance(acceptance.dsor_record, Absent)
        evidence = f"no Decision System of Record entry: {acceptance.dsor_record.reason}"
    journal = transition(
        formed.journal,
        order_id=order_id,
        target=target,
        reason=(
            f"Atreides returned {acceptance.disposition.value} for "
            f"{acceptance.obligation_id}; {evidence}"
        ),
        actor=actor,
        event=event,
    )
    return HandoffOutcome(journal=journal, acceptance=acceptance)


#: Most protective first: a delivery touching any customer account is a customer delivery.
_CAPACITY_RANK: tuple[Literal["CUSTOMER", "PAB", "PROPRIETARY"], ...] = (
    "CUSTOMER",
    "PAB",
    "PROPRIETARY",
)


def _attested_firm(
    document: CapacityDocument,
    *,
    accounts: tuple[str, ...],
    direction: FirmSecuritiesDirection,
) -> tuple[str, Literal["CUSTOMER", "PAB", "PROPRIETARY"] | None]:
    """The firm participant and, for a delivery, the seller capacity, from attested data.

    INST-1 Amendment 3 (WP1b items 1 and 4). ``accounts`` are the order's account and the
    intent's allocation accounts. Every one must be in the attested document. A delivery's
    capacity is the most protective of theirs, because Rule 15c3-3 protects the customer or
    PAB securities in it whatever the other accounts hold.
    """
    by_account = {item.account_id: item for item in document.accounts}
    unknown = sorted(account for account in accounts if account not in by_account)
    if unknown:
        raise ValueError(f"CAPACITY_ACCOUNT_UNKNOWN: {', '.join(unknown)} not attested")
    if direction is FirmSecuritiesDirection.RECEIVE:
        return document.firm_participant_id, None
    stated = {by_account[account].capacity for account in accounts}
    return document.firm_participant_id, next(item for item in _CAPACITY_RANK if item in stated)


def gross_trade_from_capture(
    captured: CaptureRecord,
    *,
    trade_digest: str,
    obligation_id: ObligationId,
    instrument: InstrumentReference,
    settlement_date: date,
) -> GrossTrade:
    """The gross-clearing input for one captured trade, its cash derived and never supplied.

    INST-1 Amendment 3 (V1). The cash is the sum of quantity x price over the captured
    executions, priced through ``derive_cash_from_fills`` (Treasury prices per 100 of par plus
    accrued interest). ``form_obligation`` refuses a clearing result whose cash disagrees.
    ``trade_digest`` is the lineage link only (the sealed execution the trade consumed, as
    the lineage assembler reads it); it carries no economics.
    """
    consideration = sum(
        (execution.quantity * execution.price for execution in captured.executions), Decimal(0)
    )
    _, _, total = derive_cash_from_fills(
        quantity=captured.quantity,
        consideration=consideration,
        settlement_date=settlement_date,
        instrument=instrument,
    )
    return GrossTrade(
        trade_id=captured.trade_id,
        trade_digest=trade_digest,
        obligation_id=obligation_id,
        quantity=captured.quantity,
        cash=total,
    )


class TradeDateRefusedError(ValueError):
    """An obligation holds when its sealed venue dates are absent or disagree."""

    disposition = Disposition.HOLD
    owner = "SYNTHETIC_ALLOCATION_OPERATIONS"

    def __init__(self, code: str, reason: str) -> None:
        self.code = code
        super().__init__(f"{code}: {reason}")


def _sealed_order(  # noqa: PLR0913 - each sealed record it checks is named
    register: LifecycleRegister,
    *,
    order_id: OrderId,
    approved_intent: ApprovedIntentEnvelope,
    approved_intent_bytes: bytes,
    instrument: InstrumentReference,
    securities_leg: SecuritiesLeg,
) -> tuple[OrderSnapshot, OrderTerms, date, ApprovedIntentPayload]:
    """The affirmed order, its sealed terms, its trade date and its intent, each checked.

    The approved side and instrument are read from the sealed intent's verified bytes, and the
    order's own sealed terms must agree with them and name that intent's digest.
    """
    intent = read_approved_intent(approved_intent, approved_intent_bytes)
    order = replay(register.events).orders.get(order_id)
    if order is None:
        raise ValueError("ORDER_UNKNOWN: the register holds no such order")
    if order.state is not LifecycleState.AFFIRMED:
        raise ValueError("an obligation requires an AFFIRMED trade")
    terms = order.terms
    if terms is None:
        raise ValueError("TERMS_ABSENT: the order carries no sealed terms")
    order_intents = {
        event.payload.intent_id for event in register.events if event.payload.order_id == order_id
    }
    if order_intents != {approved_intent.envelope_id}:
        raise ValueError("APPROVED_INTENT_UNBOUND: the order belongs to another intent")
    if terms.approved_intent_digest != digest(approved_intent):
        raise ValueError("APPROVED_INTENT_UNBOUND: the order was not sealed under this intent")
    if terms.side != intent.side:
        raise ValueError("SIDE_NOT_APPROVED: the order's sealed side is not the intent's side")
    if securities_leg.instrument_id != intent.instrument_id:
        raise ValueError("INSTRUMENT_UNBOUND: the securities leg is not the approved instrument")
    if instrument.cusip != terms.issue:
        raise ValueError("INSTRUMENT_UNBOUND: the instrument is not the sealed order's issue")
    if securities_leg.quantity != order.executed_quantity:
        raise ValueError("QUANTITY_NOT_EXECUTED: the securities leg is not the executed quantity")
    fills = [
        event
        for event in register.events
        if event.payload.order_id == order_id and event.payload.consideration > 0
    ]
    if not fills:
        raise ValueError("FILLS_ABSENT: the register holds no sealed fill for this order")
    if any(event.payload.execution is None for event in fills):
        raise TradeDateRefusedError(
            "TRADE_DATE_NOT_STATED", "sealed fill lacks venue date authority"
        )
    dates = {
        event.payload.execution.session.business_date.value
        for event in fills
        if event.payload.execution is not None
    }
    if len(dates) != 1:
        raise TradeDateRefusedError("TRADE_DATE_SPLIT", "one order spans two stated trade dates")
    trade_date = dates.pop()
    return order, terms, trade_date, intent


def form_obligation(  # noqa: PLR0912, PLR0913 - every boundary input remains explicit
    *,
    register: LifecycleRegister,
    order_id: OrderId,
    transformation: ClearingTransformation,
    clearing: GrossClearingResult,
    obligation_id: ObligationId,
    session: SessionContext,
    source_manifest: SourceManifest,
    asset_profile: AssetProfile,
    approved_intent: ApprovedIntentEnvelope,
    approved_intent_bytes: bytes,
    instrument: InstrumentReference,
    securities_leg: SecuritiesLeg,
    cash_leg: CashLeg,
    participants: tuple[ParticipantAccount, ...],
    delivery_pattern: DeliveryPattern,
    candidate_paths: tuple[CandidatePathDescriptor, ...],
    expected_finality: tuple[ExpectedFinality, ...],
    corrections: tuple[Correction, ...],
    actor: ActorRef,
    clearing_event: EventInput,
    obligation_event: EventInput,
    candidate_event: EventInput,
    account_capacity: AttestedInput | None,
    participant_registry_digest: str | None = None,
) -> FormedObligation:
    """Form one gross obligation and record readiness without building instructions.

    INST-1 Amendment 3 (V1, V2). The side is read from the sealed approved intent (its bytes
    verified against the envelope) and must equal the order's sealed side. The trade date,
    the executed quantity and the consideration are read from the order's sealed events in
    ``register``. None is taken from the caller; the caller's legs, cash and instrument are
    checked against them.
    """
    approved_intent_digest = digest(approved_intent)
    order, terms, trade_date, intent = _sealed_order(
        register,
        order_id=order_id,
        approved_intent=approved_intent,
        approved_intent_bytes=approved_intent_bytes,
        instrument=instrument,
        securities_leg=securities_leg,
    )
    if transformation.lifecycle_id != register.lifecycle_id:
        raise ValueError("clearing transformation belongs to another lifecycle")
    if transformation.output_digest != digest(clearing):
        raise ValueError("clearing transformation does not bind this clearing result")
    if obligation_id not in clearing.output_obligation_ids:
        raise ValueError("obligation identifier is not a gross-clearing output")
    if delivery_pattern is not asset_profile.settlement_pattern:
        raise ValueError("delivery pattern does not match the registered asset profile")
    if instrument.asset_class is not asset_profile.asset_class:
        raise ValueError("ASSET_PROFILE_MISMATCH")
    gross = next(item for item in clearing.obligations if item.obligation_id == obligation_id)
    if securities_leg.quantity != gross.quantity:
        raise ValueError("securities leg quantity does not match gross-clearing output")
    profile = MarketProfile(
        profile_id=asset_profile.profile_id,
        market=asset_profile.market,
        asset_class=asset_profile.asset_class,
        settlement_cycle=asset_profile.settlement_cycle,
        calendar=asset_profile.calendar,
        deadline_seconds=0,
    )
    validate_settlement_date(trade_date=trade_date, value_date=cash_leg.value_date, profile=profile)
    if session.business_date.value != cash_leg.value_date:
        # Atreides binds customer control evidence to the envelope's business date, so the
        # envelope must carry the day the obligation settles.
        raise ValueError("SETTLEMENT_DATE_CONFLICT: the session is not the cash value date")
    principal, accrued, total = derive_cash_from_fills(
        quantity=order.executed_quantity,
        consideration=order.executed_consideration,
        settlement_date=cash_leg.value_date,
        instrument=instrument,
    )
    if (cash_leg.principal, cash_leg.accrued, cash_leg.total) != (principal, accrued, total):
        raise ValueError("CASH_NOT_PRICE_TIMES_QUANTITY")
    if gross.cash != total:
        raise ValueError("CASH_NOT_PRICE_TIMES_QUANTITY: clearing cash is not derived cash")
    transformation_references = tuple(
        reference
        for reference in source_manifest.references
        if reference.kind is SourceKind.CLEARING_TRANSFORMATION
    )
    if not any(
        reference.digest == digest(transformation) for reference in transformation_references
    ):
        raise ValueError("source manifest does not bind the clearing transformation")
    approved_references = tuple(
        reference
        for reference in source_manifest.references
        if reference.kind is SourceKind.APPROVED_INTENT
    )
    if not any(reference.digest == approved_intent_digest for reference in approved_references):
        raise ValueError("APPROVED_INTENT_UNBOUND")

    direction = (
        FirmSecuritiesDirection.RECEIVE if intent.side == "BUY" else FirmSecuritiesDirection.DELIVER
    )
    capacity_document, capacity_digest = read_capacity_document(account_capacity)
    firm_participant_id, seller_capacity = _attested_firm(
        capacity_document,
        accounts=tuple(dict.fromkeys((terms.account_id, *intent.allocation_accounts))),
        direction=direction,
    )

    payload = ObligationPayload(
        source_manifest=source_manifest,
        securities_leg=securities_leg,
        cash_leg=cash_leg,
        participants=participants,
        delivery_pattern=delivery_pattern,
        candidate_paths=candidate_paths,
        expected_finality=expected_finality,
        corrections=corrections,
        seller_capacity=seller_capacity,
        account_capacity_digest=capacity_digest,
        participant_registry_digest=participant_registry_digest,
    )
    participants_by_account = {item.account_id: item for item in participants}
    if direction is FirmSecuritiesDirection.RECEIVE:
        firm_security = participants_by_account[securities_leg.receiving_account_id]
        firm_cash = participants_by_account[cash_leg.paying_account_id]
    else:
        firm_security = participants_by_account[securities_leg.delivering_account_id]
        firm_cash = participants_by_account[cash_leg.receiving_account_id]
    # The firm takes the sealed side's securities and cash duties, and it is the participant
    # the attested capacity document names, not one the caller chose.
    if firm_security.participant_id != firm_cash.participant_id:
        raise ValueError("PARTY_ROLE_MISMATCH: legs disagree with the sealed direction")
    if firm_security.participant_id != firm_participant_id:
        raise ValueError("FIRM_PARTICIPANT_UNBOUND: the firm legs are not the attested participant")
    envelope = SettlementObligationEnvelope(
        obligation_id=obligation_id,
        lifecycle_id=register.lifecycle_id,
        transformation_digest=digest(transformation),
        approved_intent_digest=approved_intent_digest,
        firm_securities_direction=direction,
        session=session,
        provenance=Provenance.POLICY_RESULT,
        payload_digest=digest(payload),
    )
    journal = transition(
        register,
        order_id=order_id,
        target=LifecycleState.CLEARING_TRANSFORMED,
        reason=f"gross clearing transformation formed {obligation_id}",
        actor=actor,
        event=clearing_event,
    )
    journal = transition(
        journal,
        order_id=order_id,
        target=LifecycleState.OBLIGATION_READY,
        reason=f"frozen settlement obligation {obligation_id} emitted",
        actor=actor,
        event=obligation_event,
    )
    journal = transition(
        journal,
        order_id=order_id,
        target=LifecycleState.SETTLEMENT_CANDIDATE_READY,
        reason="candidate path descriptors recorded; no settlement instruction built",
        actor=actor,
        event=candidate_event,
    )
    return FormedObligation(
        journal=journal,
        envelope=envelope,
        payload=payload,
        asset_profile=asset_profile,
    )
