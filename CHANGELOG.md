# Changelog

## Unreleased

Gate G3 correction to PS-3D Part 7 (aureon #156): `lc/lifecycle_export.py` writes `lc.lifecycle_export/1` from a sealed lifecycle register. Each row is an executed order event joined to exactly one venue execution report whose digest the kernel `ExecutionEvent` carries, with that event's provenance (`FACT_EXTERNAL` or `FACT_SYNTHETIC`). A tampered report, a fill with no report, a report the register never recorded, a foreign lifecycle and a non-observed provenance are each refused by name. The export carries no close price, session volume or beneficial owner: those are not L.C. facts. `execution_recorded_reason` is the one definition of the executed-event reason, shared by `apply_execution` and the export. Phase A: no run writes the export yet.

Phase A: the Common Operating Picture route `/public-summary` shows the written supervisory procedure register status and version, the Rule 3120 counts, the Consolidated Audit Trail record and feedback counts, the anti-money laundering alert count, and the surveillance dispositions from `public-summary.json` in the pack. It does not recompute them. The golden path does not write that file yet.

## 1.4.0 - 6 Dec 2026

NIGHT-1: read venue-stated trade dates from sealed fills, with owned exceptions
for absent, split or conflicting dates. The synthetic venue uses checksum-pinned
Atreides session rows, including holiday exclusions and supported early closes.

Night market access reads sealed orders, independent reference prices, and the
pinned overnight relationship register. Limit Up-Limit Down bands use both pinned
reference prices and their stated time. DAY expiry reads the sealed session date
and an independently owned venue closure; unsupported expiry rules refuse.

The Common Operating Picture (COP) night panel reads a pinned Atreides engine pack
for per-date session counts, clearing breaks, resolutions and sender messages.
The morning margin amount is explicitly unavailable pending a supported National
Securities Clearing Corporation calculation method; book positions remain visible.
All night data is synthetic and no external market submission occurs.

## 1.3.1 - 21 Nov 2026

Pin the end-to-end and strict-typing jobs to the PS-3C current Aureon and
Atreides main commits, and correct the stale pull-request labels beside the
pins.

Phase A: the confidentiality scan also fails on an ALERT- identifier and on an anti-money laundering monitoring scenario name (DEPOSIT_WITHDRAWAL_NO_TRADING, UNRELATED_ACCOUNT_TRANSFER, SECURITY_DEPOSIT_FAST_SALE). A case id is CASE-{alert_id}, so an alert id identifies a case. The golden path does not call this yet.

PS-3C Part 4B moves signed human approval verification into L.C.'s `accept_intent`
boundary. Missing, malformed, untrusted, or incorrectly bound approval attestations now
produce a refused intent before lifecycle acceptance. Runtime trust supports one generated
key per producer, installed before the first verification; no signing key is committed.

Phase A: scan every file in a publication directory and the rendered body of every Common Operating Picture GET route. A case identifier or a suspicious activity report field fails the scan. The golden path does not call this yet. That wiring is Phase B.

Phase A: build Consolidated Audit Trail records from the vendored golden-path evidence pack, pin the CAIS (CAT Customer and Account Information System) field table and the specification checksum, and show validator rejections on the Common Operating Picture exceptions panel. The golden path does not call this yet. That wiring is Phase B.

## 1.3.0 - 18 Nov 2026

Correct the PS-3 CAT validator to retain the raw account number for the FDID comparison and to
count T+3 on the declared US equities holiday calendar. Pin the aureon strict-typing checkout.
Retraction: version 1.2.0 produced a public-summary value but did not wire that value into the
live COP exception panel; its panel claim was premature.

## 1.2.0 - 18 Nov 2026

Build local Consolidated Audit Trail new-order, route and allocation records from the L.C.
evidence chain. Pin Industry Member Technical Specifications 2d v4.2.0 r4 dated 21 October
2026, derive FDIDs, apply reduced CAIS customer fields, validate linkage and timestamp precision,
and publish validator feedback with T+3 correction deadlines to the public exception summary.
Nothing is submitted and the synthetic exchange owns its execution event.

## 1.1.1 - 18 Nov 2026

Vendor the final PS-1B closure pack from Atreides merge
`e5fadaa7966d3f596f10996eca7dfa0742c05f4f`, including instruction-sourced reconciliation,
stored KYC-chain replay, pinned tax decisions, explicit account-treatment verification rows, and
customer-side position facts from the furnished confirmation. Pin the vendored bytes by SHA-256
and retain the six control-derived public Common Operating Picture rows.

## 1.1.0 - 18 Nov 2026

Vendor the PS-1 dated-books golden pack, show all six reconciliation outcomes, derive public COP
sidebar badges from golden-pack content, and display the pack's declared run identifier.

## 1.0.1 - 18 Nov 2026

Pin the MVP-5C Atreides evidence pack by SHA-256 and make the Common Operating Picture refuse
modified pack bytes with a named health reason. Refresh the sibling integration pins for the
MVP-5C aureon and Atreides closures.

## 1.0.0 - 17 Nov 2026

Close the declared-synthetic retail minimum viable product from MVP-0 through MVP-5B. The Common
Operating Picture now reads the pinned Atreides golden-path pack, keeps engine dispositions beside
independent invariants, distinguishes human and service actors, surfaces early-warning drafts, and
reports golden-path source configuration in health output.

## 0.2.8 - 9 Nov 2026

Load synthetic account-status trust anchors from checksum-pinned package configuration and
refuse unpinned, revoked, expired, and wrong-producer signatures by name.

## 0.2.7 - 9 Nov 2026

Verify Atreides account status with producer-bound Ed25519 signatures, require explicit
recommendation state for natural persons, and prevent generic lifecycle transitions from
changing sealed order terms.

## 0.2.6 - 9 Nov 2026

Resolve account type from Atreides status evidence and run the recommendation profile gate on
intent acceptance, parent splitting, and order replacement.

## 0.2.5 - 9 Nov 2026

Gate recommended synthetic retail orders on current complete customer profile evidence.

## 0.2.4 - 7 Nov 2026

Pass attested account status through cancel and replace controls.

## 0.2.3 - 7 Nov 2026

Resolve pinned sibling packages in a required strict typing job.

## 0.2.2 - 7 Nov 2026

Allow builders to enable check-gated auto-merge while preserving Bill's sole release authority.

## 0.2.1 - 7 Nov 2026

Clarify merge authority. This documentation release changes no runtime behavior.

## 0.2.0 - 7 Nov 2026

Read Atreides' attested account-status document at market access and refuse every order whose
account is not ACTIVE, or whose status evidence is missing, stale, unreadable, or tampered.
