# Legate COP data dictionary

**Authority:** COP-2 WP-0, amended by COP-2-AMD1.  
**Status:** source contract for COP-2. A rail badge, clock, or exception field must have a
row here before it is rendered.

COP means Common Operating Picture. C2 means command and control. DSOR means Decision
System of Record. SLA means service-level agreement.

## Reading rules

1. The only disposition colours are kernel `Disposition` values — `PASS`, `HOLD`, `BLOCK`
   and `INDETERMINATE` — plus the visibly hatched `Absent` state.
2. `Absent` is the kernel `Absent` evidence value, not zero, an empty collection, or a grey
   version of `PASS`. A source that cannot be read never supplies a zero.
3. Status text such as *Investigating*, *Monitoring*, *Awaiting decision*, *Review due* and
   *Written off* appears under a disposition. It never selects a colour.
4. A composite is no greener than its weakest current input. Stale last-good values may be
   shown as stale evidence but do not determine the current disposition.
5. Layer clocks come only from kernel `EventTimes` in published records. Venue windows come
   from a published cutoff table. Neither is derived from the COP process's wall clock.
6. Missing producers render `Absent` in production. Synthetic values exist only with
   `LEGATE_DEMO=1`, and every synthetic tile identifies itself as demo data.

## Source register

| Key | Repository and published document | Publication cadence | Staleness threshold | Current state |
|---|---|---|---|---|
| `program` | `br-collab/L.C.`, packaged `cop/program.yaml` | On deploy | Does not age | Published with Legate |
| `github` | GitHub REST documents for commits, workflow runs, tags and pull requests | Live request | 5 minutes | Live |
| `aureon-snapshot` | `br-collab/aureon`, public `/api/snapshot` | Live request | 5 minutes | Live; no kernel `EventTimes` |
| `cash-leg` | `br-collab/aureon`, public `/api/cashleg/demo` document prepared by Atreides | Live request in demo | 5 minutes | Reachable demonstration document; admitted only in `LEGATE_DEMO=1`. Production has no cash-leg producer, cutoff table or clocks |
| `agents` | `br-collab/Project-Atreides`, activation snapshot configured by `ATREIDES_AGENTS_URL` | On push and nightly | 26 hours | Producer exists; deployment URL may be absent |
| `advisories` | `br-collab/Project-Atreides`, synthetic customer protection advisory document configured by `ATREIDES_ADVISORIES_URL` | On push and nightly | 26 hours | `NotConfigured` when unset; malformed, failed or stale documents remain `INDETERMINATE` |
| `traceability` | `br-collab/Project-Atreides`, full-run synthetic requirement evidence configured by `ATREIDES_TRACEABILITY_URL` | On push to `main` | 26 hours | `NotConfigured` when unset; partial, malformed, failed or stale documents remain `INDETERMINATE` |
| `lc-layer-clock` | `br-collab/L.C.`, versioned layer-clock document configured by `LC_LAYER_CLOCK_URL` | Live request | 5 minutes | Producer and reader exist; deployment URL may be absent; an empty register cannot publish |
| `c2-escalations` | `br-collab/L.C.`, C2 escalation queue configured by `C2_ESCALATIONS_URL` | Live request | 5 minutes | Reader and demo producer exist; live publication may be absent |
| `lifecycle` | Versioned funded, unfunded and FICC-netted slice documents published from real CI executions; the FICC document labels its member seat and both net settlement legs | `LC_LIFECYCLE_BASE_URL` over HTTPS | 26 hours | `NotConfigured` when the variable is unset; malformed, failed or stale documents hold at `INDETERMINATE` |
| `EQ-1 equities` | Six synthetic publications: books, margin, market-access decisions, protection projections, account capacity and locates | `LC_LIFECYCLE_BASE_URL` over HTTPS | 26 hours | Every document is required; a missing or malformed document makes the lifecycle source `INDETERMINATE` |
| `breaks` | Atreides cross-layer break records | Live request when connected | 5 minutes | No producer |
| `holds` | Aureon hold records | No producer | Not applicable | No aggregate producer |
| `dsor` | Aureon decision system of record authority-decision feed | No producer | Not applicable | No published feed |
| `controls` | Aureon/Verana screening outputs and control-test results | Live request when connected | 5 minutes | No aggregate producer |
| `limits` | Atreides cash exposure plus Aureon Kaladan limit definitions | No producer | Not applicable | No published limit definitions |
| `cutoffs` | Published trading-session, Fedwire and NSCC cutoff table | No producer | Not applicable | No producer |
| `ofr` | Published Office of Financial Research stress reading used in production | No COP feed | Not applicable | Test and production series difference must remain visible |

## L.C. production-module register

A module existing is not evidence that its records are published. The table maps every
production module under `lc/` to the composite that can render its output, or to the Blind
spots entry that states why it cannot yet render. The module paths are literal and checked
by the test suite so a new module cannot arrive without a dictionary decision.

| Module | Owned record or rule | Rendered composite or Blind spots consumer | If unpublished |
|---|---|---|---|
| `lc/events.py` | `OrderEvent`, `OrderEventPayload` and the `LifecycleState` vocabulary | Versioned `lifecycle` documents; source absence is listed under Blind spots | No inferred state; unavailable or stale documents are `INDETERMINATE` |
| `lc/cat.py` | CAT new-order, route and allocation records built from the vendored golden-path evidence chain, plus local validator feedback | Phase A rejection rows and correction deadlines on the exceptions panel, read from the feedback file `validate` already wrote | No submission; no firm execution event; a feedback file that does not match the pack is absent |
| `lc/lifecycle.py` | Append-only `LifecycleRegister`, transitions, explicit `NOT_REACHED`, and deterministic replay | Lifecycle board; newest recorded event also supplies the L.C. layer-clock projection | No empty row and no invented clock |
| `lc/approval_attestation.py` | Pinned verification of signed human approval evidence bound to the exact intent digest and approving actor | Order admission refusal only; approval identity is not rendered | Missing, malformed, untrusted, expired, or incorrectly bound approval evidence is refused before intent acceptance |
| `lc/recommendation_profile.py` | Current and complete customer-profile input gate for recommended synthetic retail orders | Order admission refusal only; it does not judge best interest or publish identity data | Missing, stale, incomplete or cross-account profile evidence is refused by name |
| `lc/trust_anchors.py` | Package-owned account-status signing keys with producer, validity, and revocation constraints | Internal verification input only; no key material is rendered | Caller-selected, unknown, wrong-producer, revoked, expired, or invalid signing evidence is refused by name |
| `lc/asset_profile.py` | Registered non-economic lifecycle-path profiles: settlement pattern, cash representation, custody, conditional execution and finality evidence | Profile selection is projected into the obligation's candidate-path and expected-finality evidence; lifecycle publication remains transcript-derived | No profile may supply or alter trade economics |
| `lc/institutional.py` | Institutional instrument identity, market profile, settlement-calendar, pricing-increment and derived-cash controls | Refusal reasons reach the lifecycle publication; unresolved cross-artifact bindings remain named under Blind spots | No missing instrument, calendar or regulatory input is converted to a literal result |
| `lc/metamorphic.py` | Seeded BB3 lifecycle variants and the shared conservation, lineage, idempotency and finality-separation assertions | Research test evidence only; no operational composite treats generated variants as production facts | A failed invariant remains a named research result and is never converted to PASS |
| `lc/counterfactual.py` | BB1 strict reader and comparison of price-only versus settlement-aware policy results over one sealed synthetic scenario, with the clearing method named on every candidate | Research test evidence only; no counterfactual result is rendered as a production lifecycle | Synthetic outcome frequencies remain synthetic facts, never forecasts or production evidence |
| `lc/policy.py` | Versioned execution policy gate, market-evidence freshness, operator decision and execution application | Lifecycle board state and reason through the published `lifecycle` documents | No policy result is inferred from a later execution |
| `lc/execution_received.py` | A received kernel execution event, keeping that event's identity and provenance | Not rendered: no COP tile reads a received execution yet | Receiving an execution is never shown as capture, allocation, or any later stage |
| `lc/lifecycle_export.py` | Executed order events from a sealed lifecycle register, each joined to one venue report, with that venue event's provenance | Not rendered: aureon equities surveillance reads the export file | Never carries close price, session volume or beneficial owner; those are not L.C. facts |
| `lc/trade.py` | Capture, allocation, match/affirmation and `OpenException` records | Lifecycle board; exception output requires a future `breaks` or exception producer already listed under Blind spots | No exception is presented as a live break |
| `lc/clearing.py` | Bilateral gross output and conservation, plus the atomic verify-and-record entrypoint for an attested FICC GSD novated/netted result | Lifecycle board for bilateral gross; `ficc-netted.json` for the FICC result | No clearing checkpoint is inferred from obligation existence; an unattested FICC payload is refused |
| `lc/ficc.py` | Strict out-of-tree reader for Atreides' attested FICC GSD bytes and the five-fact member-seat lifecycle publication with net par and signed settlement money | `ficc-netted.json` on the `lifecycle-document` branch and the COP lifecycle board | Digest mismatch, unknown shape, unbuilt agency or missing fact is never rendered as a FICC result |
| `lc/repo.py` | Strict digest verification and parsing of Atreides' exact FICC DVP/GCF repo bytes | Repo publications and the COP lifecycle board | No translation; the Cato slot cites CATO-D1's OFR cleared-repo series as context and does not present them as embedded price observations |
| `lc/market_access.py` | Direct-and-exclusive pre-trade controls, digest-verified capacity and locate inputs, terminal decisions, and immutable limit changes for equities releases | Equities publications and the COP lifecycle board | No child order reaches execution without a recorded pass; missing, stale, malformed, or mismatched evidence is a named refusal, never PASS |
| `lc/session_access.py` | Venue-stated session and trade date, independent overnight price references and checksum-pinned overnight relationships | Night-session market-access decision records | Missing venue, quote or relationship authority refuses; the order cannot supply dates or eligibility |
| `lc/oms.py` | Replay-based cancel, replace, expiry and authority-bound firm/account/strategy halt and release controls | OMS order/allocation publication and COP lifecycle board | Unsealed terms, missing stated dates or independently owned session closure, missing halt authority or failed replacement gates refuse; unsupported DAY interpretations remain open |
| `lc/oms_publication.py` | Strict `lc.oms_orders_allocations/2` emitter for sealed terms, independent synthetic fills, conserved allocations, firm-control events and the GR-1 closed-trade result | `oms-orders-allocations.json` on the lifecycle publication branch and COP lifecycle board | Unknown or malformed publications are refused by the COP parser rather than rendered partially; a closed trade must state CCP settlement, both reconciled legs, books posting, zero unexplained breaks and byte-identical replay |
| `lc/obligation.py` | L.C.-owned obligation payload, frozen `SettlementObligationEnvelope` formation, and recorded Atreides handoff result | Lifecycle board obligation and handoff checkpoints through the published `lifecycle` documents | No acceptance or settlement state is inferred |
| `lc/options.py` | Listed option series (OSI identity derived from the terms, deliverable stated component by component, adjusted deliverables only with OCC evidence), position accounts, and the premium and exercise asset profiles | Not rendered: no COP tile reads option series yet | No contract size is assumed, and an adjusted deliverable is never shown without its evidence |
| `lc/option_clearing.py` | Admission of a central counterparty's novation of a listed option trade: the received bytes match the attested digest, parse strictly as L.C.'s own record, and re-serialise to exactly those bytes | Not rendered: no COP tile reads novations yet | A novation that fails admission is never shown as cleared |
| `lc/occ_margin.py` | OCC margin and clearing fund requirements ingested from reports, never computed; the firm's own estimate labelled `APPROXIMATION` with `FORECAST` provenance, its method and limitations; variance classified against a firm tolerance | Not rendered: no COP tile reads margin yet | An estimate is never shown as OCC or STANS output, and an absent report is never shown as zero |
| `lc/occ_rules.py` | The versioned OCC source-and-rule table and its loader: every OCC figure with URL, source kind, retrieval DTG, SHA-256, saved file name and verbatim text; incomplete, unsupported or hash-mismatched items refused | Not rendered: no COP tile reads OCC rules yet | A refused or absent item is never shown as a figure |
| `lc/occ_membership.py` | OCC Rule 301(b)(1) minimum net capital for a broker-dealer: the greater of the fixed minimum and the leg for the firm's standard, read from the OCC table and checked against net capital evidence an entitled caller supplies | Not rendered: no COP tile reads membership yet | PASS is never shown as OCC membership or approval, and HOLD never as a refusal by OCC |
| `lc/option_exercise.py` | Exercise, assignment and expiry of listed options: OCC's standard assignment wheel with an injected start position, exercise by exception at the threshold in the OCC table, exercise notices, and deliverables per contract count | Not rendered: no COP tile reads exercise or assignment yet | A modelled assignment is never shown as OCC's, and an INDETERMINATE decision never as exercised or expired |
| `lc/option_obligation.py` | Listed option settlement obligations through the existing obligation path: a premium per side of a novation, bound to its execution event, and per exercising or assigned account the deliverable against the strike, bound to the exercise and its assignment; adjusted deliverables one obligation per component | Not rendered: no COP tile reads option obligations yet | An option obligation is never shown as submitted or settled: L.C. only forms it and hands it to Atreides |
| `lc/option_adjustment.py` | Evidence-backed OCC contract adjustments linked to corporate actions by opaque event and source identifiers, with effective dating and retained prior terms | Not rendered: no COP tile reads option adjustments yet | An unmatched event is flagged, and L.C. ingests the notice's deliverable without calculating an adjustment |
| `lc/layer_clock.py` | Versioned `LayerClockDocument` projected from the newest event in a non-empty register | L.C. clock strip through `lc-layer-clock` | Hatched `Absent` under the clock-strip rule below |

## Side-rail badges

The badge value is supporting text (usually a count). The badge colour always comes from the
listed kernel disposition rule.

| Rail item | Kernel type and rule | Source key(s) | If unread or absent |
|---|---|---|---|
| **Now** | Worst kernel `Disposition` of current items requiring authority, changes, and stale clocks/feeds; count is `Recorded[int] \| Absent` | All section sources below | `Absent` when no required source is readable; never “0 needs you” |
| **Trades** | Worst `Disposition` of `LifecycleRow`, whose cells represent `ApprovedIntentEnvelope`, `ExecutionEvent`, `ClearingTransformation`, `SettlementObligationEnvelope` and `ObligationAcceptanceRecord` | Published `lifecycle` documents | `NotConfigured` until `LC_LIFECYCLE_BASE_URL` is set; then malformed, failed or stale documents are `INDETERMINATE` |
| **Exceptions** | Worst exception `Disposition`; count is `Recorded[int] \| Absent`. No owner forces `BLOCK` | `breaks`, `c2-escalations`, `holds`, `dsor` overrides | Hatched `Absent`; never an empty register presented as zero |
| **Cash & liquidity** | Worst `Disposition` of funding, cutoff evidence and exposure-versus-limit; supporting count is `Recorded[int] \| Absent` | `cash-leg`, `cutoffs`, `limits` | Hatched `Absent` in production until all required producers publish. `/api/cashleg/demo` values appear only in demo mode |
| **Decisions** | Worst `Disposition` of C2 escalations and DSOR authority records; count is `Recorded[int] \| Absent` | `c2-escalations`, `dsor` | `Absent` if neither feed is readable; partial coverage is `INDETERMINATE`, not `PASS` |
| **Controls & compliance** | Worst `Disposition` of recorded control results. No test evidence is `INDETERMINATE` | `controls`, relevant `github` control-test runs | Hatched `Absent` when no control inventory is published; missing evidence is never passing |
| **Risk limits** | Worst `Disposition` of `Recorded` exposure and `Recorded` limit; utilisation bands are policy results at 80%, 90% and 100% | `limits`, `cash-leg` | Hatched `Absent` until limit definitions publish; exposure alone cannot produce utilisation |
| **Agents** | `AgentsSnapshot.disposition`, itself kernel `Disposition`; supporting text is recorded running/total count | `agents` | Hatched `Absent` when not configured; `INDETERMINATE` when configured but unreadable or stale |
| **Programme** | Worst `Disposition` of repository main CI, scheduled checks, deploy drift and operating-source freshness; hand-maintained program statuses are excluded | `github`, `aureon-snapshot` | `INDETERMINATE` for an unread operating source; never green from the remaining subset |
| **Blind spots** | Each entry is `Absent` evidence or a source/layer/contract limitation; count is `Recorded[int]` and is invariantly greater than zero | Computed from every source above plus the maintained contract-gap list | The rail item itself remains visible. Failure to compute the list is `INDETERMINATE`, never zero |

## Clock strip

`event_time`, `observation_time`, `processing_time` and optional `decision_time` keep their
distinct meanings from kernel `EventTimes`. The strip displays the latest record's
`event_time` explicitly; it does not reconcile clocks.

| Clock | Kernel type | Repository and published document | If unread or absent |
|---|---|---|---|
| **Aureon** | `EventTimes` from the newest current `ApprovedIntentEnvelope` record | Published `lifecycle` document | Hatched `Absent` when that document is unavailable or stale. `/api/snapshot` has no `EventTimes` and may not substitute its fetch time |
| **L.C.** | `EventTimes` from the newest event in a non-empty `LifecycleRegister`; the strip displays `event_time` and freshness is aged from `processing_time` | `L.C.`; versioned layer-clock document configured by `LC_LAYER_CLOCK_URL` | Hatched `Absent` when the URL is unconfigured, the document is unreadable or malformed, or its `processing_time` is stale. An empty register cannot publish a clock |
| **Atreides** | `EventTimes` from the newest current `ObligationAcceptanceRecord` or settlement record | Published `lifecycle` document | Hatched `Absent` when that document is unavailable or stale; activation `taken_at` is feed freshness, not the settlement-layer clock |
| **Trading session** | `Recorded[MarketSession] \| Absent`, paired with the source record's `EventTimes` | Future published session document; not local time | Hatched `Absent` until published |
| **Fedwire state and close** | `Recorded[str] \| Absent` state and `Recorded[datetime] \| Absent` close from a versioned cutoff table | `cutoffs` | Hatched `Absent`; do not calculate from wall time or copy a remembered schedule |
| **Next NSCC cycle** | `Recorded[datetime] \| Absent` from a versioned cutoff table | `cutoffs` | Hatched `Absent`; do not calculate from wall time |
| **Last full refresh** | COP observation `Recorded[datetime]`; not a domain `EventTimes` clock | Legate refresher after every configured source answers | `Absent` until one clean refresh completes; retain a stale value only with an explicit stale label |

Every external feed also exposes its last-good-reading age under **Blind spots**. That entry is
`INDETERMINATE` when stale and `Absent` when never read. The `ofr` feed entry must state the known
Cato test-versus-production series difference on the glass.

## Exception register and drawer

The configured Atreides break source supplies a synthetic, experimental and advisory-only
register. Other exception kinds remain `Absent` until their required producers publish. The
types below define the reader contract; they do not authorize Legate to invent or write any field.

| Field | Kernel type or kernel-backed rule | Repository and published document | If unread or absent |
|---|---|---|---|
| **Exception ID** | `Recorded[str] \| Absent`; non-empty and stable in its producer | `breaks`, `c2-escalations`, `holds`, or `dsor` | The record is not admitted without an ID; the register source is malformed and `INDETERMINATE` |
| **Kind** | `Recorded[str] \| Absent`: Break, Escalation, Hold or Override | Same producer as the exception | `Absent`; never inferred from wording |
| **Lifecycle/trade ID** | Kernel lifecycle identifier carried by the relevant envelope or C2 packet, represented as `Recorded[str] \| Absent` at the reader | Same producer; `EscalationPacket.lifecycle_id` for C2 | `Absent`; do not join on a guessed identifier |
| **Title/summary** | `Recorded[str] \| Absent` | Same producer; `EscalationPacket.summary` for C2 | `Absent`; do not synthesize a cheerful fallback |
| **Root-cause class** | `Recorded[str] \| Absent` | Exception producer | `Absent`; “unknown” is displayed as absence, not a class |
| **Disposition** | Kernel `Disposition` | Producer disposition, then COP fail-closed rules | `INDETERMINATE`; a missing owner overrides it to `BLOCK` |
| **Status text** | `Recorded[str] \| Absent`; presentation text under `Disposition`, never a colour | Exception producer | `Absent`. Written off is distinct from resolved and retains its own disposition |
| **First recorded time** | Kernel `EventTimes.event_time` from the first record that states the exception; its observation and processing times remain available in the trail | Exception producer | `Absent`; SLA age and time left also become `Absent` |
| **First recorded layer** | `Recorded[str] \| Absent`, naming the layer that supplied those `EventTimes` | Exception producer | `Absent`; the COP observation clock may not substitute |
| **Age** | Policy result `now - first EventTimes.event_time`, represented as `Recorded[timedelta] \| Absent` | Computed only after the first record is read | `Absent`; never starts from when the COP noticed the exception |
| **SLA target** | `Recorded[timedelta] \| Absent` from a published, versioned SLA table referenced by the exception | Future SLA publication alongside exception sources | `Absent`; age may display but “within SLA” may not |
| **Time left / past target** | Policy result `SLA target - age`, `Recorded[timedelta] \| Absent` | Computed from the two preceding recorded values | `Absent` if either input is absent or stale |
| **SLA utilisation** | Policy result `age / target`, `Recorded[decimal] \| Absent`; amber at 75%, red past 100% | Computed | `Absent` if either input is absent; no zero-width success bar |
| **Owner** | Kernel `ActorRef` wrapped as `Recorded[ActorRef] \| Absent` | Exception or DSOR actor record | Missing owner is shown as `Absent` evidence and forces the exception disposition to `BLOCK` |
| **Ownership history** | Append-only assignments carrying prior owner, assigned `ActorRef`, authenticated changing actor, observation time and kernel `Provenance` | Atreides break publication | Missing or non-contiguous history rejects an assigned record; an ownerless record remains explicit fail-closed intake |
| **What closes it** | `Recorded[str] \| Absent`; a specific closure condition, not an action in Legate | Exception producer | `Absent`; the drawer never invents a remedy |
| **Authority link** | `Recorded[str] \| Absent` URI to the system where authority lives | C2 packet or DSOR publication | Link omitted and field shown `Absent`; Legate never substitutes a write control |
| **Written-off marker** | `Recorded[bool] \| Absent` backed by an `AuthorityRecord`/DSOR decision | `dsor` | `Absent`; never inferred from a status string. Written off is counted separately from resolved |
| **Resolution record** | Break-bound evidence kind, authenticated actor, observation time, evidence reference, detail and kernel `Provenance` | Atreides break publication, `dsor`, or another exception producer | `Absent` or mismatched evidence rejects a resolved record; matching alone is not a closure evidence kind |
| **Trail layer** | `Recorded[str] \| Absent` for each trail entry | The published record supplying that entry | Entry omitted if its source identity is malformed; expected-but-missing layer is an explicit `Absent` entry |
| **Trail time** | Kernel `EventTimes` for each trail record | The published record supplying that entry | `Absent`; never replaced by COP observation time |
| **Trail state** | Kernel `Disposition` plus separate status text | The published record supplying that entry | `INDETERMINATE` when unreadable; expected-but-unbuilt layer is `Absent` |
| **Trail evidence/provenance** | Kernel `Provenance` and `Recorded[str] \| Absent` evidence reference | The published record supplying that entry | `Absent`; no unsupported narrative is displayed |

## Exception-health derivations

These panel-14 values are derived only from current exception records admitted under the table
above. If the register is `Absent` or unreadable, every health value is `Absent`, never zero.

| Value | Kernel-backed rule | Inputs | If unavailable |
|---|---|---|---|
| Age buckets (<1h, 1–4h, 4–24h, >24h) | `Recorded[int] \| Absent` counts over recorded age | First record `EventTimes` | All buckets `Absent` |
| Resolved within SLA | `Recorded[decimal] \| Absent`; written-off records excluded from resolved numerator and reported separately | Resolution record, first record time, SLA target | `Absent` if any required population field is unavailable |
| Written-off count | `Recorded[int] \| Absent` | DSOR-backed written-off marker | `Absent`; never folded into resolved |
| Repeat root causes | `Recorded[tuple[str, ...]] \| Absent` grouped by recorded root-cause class | Root-cause class and stable exception ID | `Absent`; no grouping of unknown causes |
| Trend | `Recorded[tuple[int, ...]] \| Absent` over a published reporting cadence | Versioned exception history | `Absent` until history is published; do not reconstruct from process memory |

## Permanent governance statement

While CAOM-001 applies, every page displays exactly: **“Single operator: no separation of
duties.”** This is policy text, not a disposition and not evidence that a second reviewer exists.

## Rendered-panel reconciliation

This register closes the display-to-source audit for the fields outside the exception and
governance/risk registers above. “Absent” is a real source result: it means that production has
no qualifying producer, not that the value is zero or passing.

| Panel and rendered field or badge | Type or rule | Real source, or Absent |
|---|---|---|
| **Banner — overall program state badge and reasons** | Worst current kernel `Disposition` across main CI, scheduled checks, Aureon snapshot/drift/pending-drop evidence, agent activation and operating-source freshness; hand-maintained work status is excluded | `github`, `aureon-snapshot`, `agents`; `INDETERMINATE` when any required operating input is unreadable |
| **Banner — last clean refresh, last attempt, page rendered, refresh interval** | COP observation datetimes and configured interval; never domain `EventTimes` | Legate refresher and settings; last clean refresh is `Absent` until one clean refresh completes |
| **Now — needs you, changed, stale clocks/feeds** | Overall reasons; exception-source badge; source freshness | Same inputs as Banner, plus `breaks`, `c2-escalations`, `holds`, `dsor`; change history is `Absent` without a producer |
| **Wave board — wave/work identifier, name, status, packages, evidence, next action and owner** | Versioned programme records; status badge uses the declared work status, not a domain disposition | `program` (`cop/program.yaml`) |
| **Repositories — main commit** | Recorded Git commit Secure Hash Algorithm identifier | `github`; `Absent` when unreadable |
| **Repositories — CI on main and workflow rows** | Worst recorded workflow `Disposition`, workflow name, status/conclusion and link | `github`; `INDETERMINATE` when checks cannot be read |
| **Repositories — latest tag** | Recorded tag name or recorded no-tags result | `github`; `Absent` when unreadable |
| **Repositories — pull request number/title/draft, opened time, age, checks and merge state** | GitHub pull-request record; age derives from its GitHub creation clock | `github`; `Absent` when unreadable, never an invented empty list |
| **Live Aureon — snapshot badge** | Snapshot freshness and shape disposition | `aureon-snapshot`; `INDETERMINATE` when stale or malformed |
| **Live Aureon — deployed commit, stack, positions, pending decisions, market open** | Recorded snapshot fields; each field has its own observed/absent badge | `aureon-snapshot`; any missing field is `Absent` and is not inferred |
| **Live Aureon — deploy drift badge and compared commits** | Policy result comparing recorded deployed commit with GitHub `main` | `aureon-snapshot`, `github`; `Absent` if either commit is unavailable |
| **Live Aureon — pending-drop badge, comparison count, before/after pending and commits, detection time** | Process-local AUR-I-17 observation; detection time is explicitly a COP clock | `aureon-snapshot` observations held by Legate; `Absent` before comparable observations exist |
| **Agents — aggregate badge, phase, synthetic marker, halt state and activation tick** | `AgentsSnapshot` fields and disposition; tick is producer freshness, not a settlement clock | `agents`; `Absent` when the endpoint is not configured |
| **Agents — identifier, tier, role, output, observation time, claim kind, handoff basis/refusal and counts** | Recorded activation-agent fields; optional handoff/refusal values are `Recorded \| Absent` | `agents`; missing optional evidence stays hatched `Absent` |
| **Requirement coverage — requirement identifier, run status, marked tests, run commit and evidence digest** | Synthetic full-run test evidence; `COVERED` means only that every marked test passed | `traceability`; `UNTESTED` rows sort first, and an unread source is `INDETERMINATE`, never an empty clean state |
| **Lifecycle — board/row badge, lifecycle identifier and unknown count** | Worst checkpoint `Disposition`; kernel lifecycle identifier | Versioned `lifecycle` document; `NotConfigured` until its base URL is set |
| **Lifecycle — checkpoint, layer, detail, disposition, provenance and stamped time** | The five frozen envelopes plus settled state; source-layer `EventTimes` only | Versioned `lifecycle` document; explicit `Absent` remains hatched and never reads as PASS |
| **Lifecycle — OMS order terms, state history, fills, allocations, firm halts and closed trade** | `lc.oms_orders_allocations/2`; sealed `OrderTerms`, independently emitted synthetic fills, market-access decisions, conserved allocation records, authority-bound halt/release events and the GR-1 FICC DVP close | `oms-orders-allocations.json` on the L.C. `lifecycle-document` branch; malformed or absent evidence is `INDETERMINATE` |
| **Escalations — queue/packet badge, packet and lifecycle identifiers, trigger, summary, raised/waiting, findings and unknowns** | Published `EscalationPacket`; waiting derives from packet `raised_at` | `c2-escalations`; production is `Absent` when unconfigured |
| **Breaks — panel/row badge, object, left/right claims and layer clocks** | Cross-layer break record with producer dispositions and producer timestamps | `breaks`; no production producer, demo only |
| **Cash leg — panel badge, scenario, boundary and funding disposition** | Demonstration document disposition and text | `cash-leg`; admitted only in `LEGATE_DEMO=1`, otherwise `Absent` |
| **Cash leg — rail, finality class and net-debit-cap headroom** | Recorded demonstration-document fields | `cash-leg`; demo only, otherwise `Absent` |
| **Cash leg — cutoff headroom, rail clock and trading-session clock** | `Recorded \| Absent`; no wall-clock calculation | `cutoffs` and future cash-leg producer; currently `Absent` even in the demo response because the endpoint does not publish them |
| **Blind spots — kind badge, name, detail and remedy** | Computed source/layer/contract limitation; count cannot be zero | Every registered source plus maintained layer/contract gaps |
| **Scheduled checks — repository, workflow, run badge and run time** | Latest scheduled GitHub Actions run and its GitHub clock | `github`; `Absent` when unreadable |
| **Open decisions — panel badge, identifier, title, owner, opened date and age** | Versioned programme decision; age derives from its recorded opened date | `program`; an unreadable programme file is `Absent`, not “no decisions” |

### Reconciliation result

- **Rendered panel without a dictionary row:** none after this reconciliation.
- **Dictionary row without a rendered panel:** none. Source-register entries such as `holds`,
  `dsor`, `controls`, `limits`, `cutoffs`, and `ofr` feed rendered composite panels or Blind
  spots; they are not promised as standalone panels.
- **Known absent producers:** breaks, holds, DSOR, controls, limits, cutoffs, the
  production cash leg, and a COP OFR feed remain Absent as stated in the source register.

## Governance, controls and risk panels

These panels admit demo records only under `LEGATE_DEMO=1`. Production remains `Absent` until
the source register names a published producer.

| Field | Kernel type or kernel-backed rule | Source key | If unread or absent |
|---|---|---|---|
| **Governance event** | Stable `Recorded[str]` ID and event kind | `dsor`, `aureon-snapshot`, `github` | Panel `Absent`; no empty audit trail |
| **Decision actor** | Authenticated kernel `ActorRef` | `dsor` | Event rejected; actor is never inferred |
| **Decision time** | Kernel `EventTimes`, displaying `decision_time` when recorded | `dsor` | `Absent`; COP observation time never substitutes |
| **Doctrine and evidence** | Recorded doctrine version and evidence references with kernel `Provenance` | `dsor` | `Absent`; no unsupported decision narrative |
| **Control result** | Kernel `Disposition` plus separate status text | `controls` | `INDETERMINATE` when test evidence or its `EventTimes` is absent, never `PASS` |
| **Regulatory mapping** | Recorded control-to-rule references | `controls` | `Absent`; no inferred mapping |
| **Risk exposure and limit** | Recorded `Decimal` values sharing a unit | `limits`, `cash-leg` | Panel `Absent` unless both are published |
| **Risk utilisation** | `exposure / limit`; `PASS` below 80%, `HOLD` at 80–99.99%, `BLOCK` at or above 100% | Computed only from recorded exposure and limit | `Absent`; an exposure without a limit is not zero utilisation |
| **Risk clock** | Kernel `EventTimes` from the source measure | `limits`, `cash-leg` | `Absent`; local wall time never substitutes |
