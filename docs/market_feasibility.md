# Phase 0 — Market structure and data feasibility

Status: OPEN. No authorized live data source verified in this repository. Desk review started 2026-12-07; see [ADR-0002](../research/decisions/0002_phase0_public_desk_review.md).

| Question | Evidence required | Status |
|---|---|---|
| Event/tier identifiers and substitutions | Official source or permitted sample | Open |
| Bid/ask meaning, displayed quantities, matching priority | Platform rules and verified sample | Partial: bids are bank authorizations charged only if filled; priority unverified (ADR-0002 F3) |
| Order vs request, trade vs cancellation | Documented event types or transaction receipts | Open |
| Trading, transfer, last entry and fulfillment cutoffs | Per-event source with observation timestamp | Open: delivery lag and 1-hour pre-doors QR unlock documented; no trading cutoff rule found (ADR-0002 F4) |
| Buyer fee, seller fee, taxes and adjustments | Actual quote/receipt or documented schedule | Partial: event page shows all-in buyer price; separate seller fee; no schedule or taxes stated (ADR-0002 F2) |
| Relisting and ownership/transfer eligibility | Official rules and ticket-specific restrictions | Partial: held tickets can be relisted; ticket-specific restrictions unverified (ADR-0002 F4) |
| Automated data collection, retention and research use | Written permission or explicitly applicable official terms | Not permitted pending permission: robots.txt disallows generic crawlers; Terms not yet read (ADR-0002 F1) |
| Commercial resale and automated execution | Platform permission and applicable legal review | Open |

Store evidence references, date observed, scope, confidence and reviewer in `research/decisions/`. Do not collect payment credentials. If permission is unavailable, use manual permitted exports, own transaction records and synthetic experiments, without circumventing access controls.

Public starting point: https://www.crowdvolt.com/ . No endpoint or universal cutoff is asserted.
