# Phase 0 — Market structure and data feasibility

Status: OPEN. No authorized live data source verified in this repository. Desk review 2026-12-07; see [ADR-0002](../research/decisions/0002_phase0_public_desk_review.md) and [ADR-0003](../research/decisions/0003_phase0_1_feasibility_assessment.md). **Exit gate not met.** Phase 1 infrastructure proceeds offline only (ADR-0003 decision 2).

| Question | Evidence required | Status |
|---|---|---|
| Event/tier identifiers and substitutions | Official source or permitted sample | Open |
| Bid/ask meaning, displayed quantities, matching priority | Platform rules and verified sample | Partial: listings (asks) and offers (bids); offers are expiring card authorizations filled when a seller chooses to sell; priority and expiry duration unverified (ADR-0003 §1) |
| Order vs request, trade vs cancellation | Documented event types or transaction receipts | Partial: offers can be deleted, expire or fill; completed sales are final; disappearance is ambiguous (ADR-0003 §1, §5) |
| Trading, transfer, last entry and fulfillment cutoffs | Per-event source with observation timestamp | Open: 24-hour delivery window, faster near event; QR unlock 1 hour before doors; no trading cutoff rule published. Per-event cutoff evidence registry implemented (ADR-0003 §2) |
| Buyer fee, seller fee, taxes and adjustments | Actual quote/receipt or documented schedule | Partial: all-in buyer display; separate seller fee; no schedule or taxes stated; payouts can be locked until after the event (ADR-0003 §4) |
| Relisting and ownership/transfer eligibility | Official rules and ticket-specific restrictions | Partial: no custody; transfer on the original provider; relisting allowed; provider-specific restrictions unverified (ADR-0003 §3) |
| Automated data collection, retention and research use | Written permission or explicitly applicable official terms | Not permitted pending permission: robots.txt disallows generic crawlers; no public API; Terms unreadable by tools, human reading required (ADR-0003 §6) |
| Commercial resale and automated execution | Platform permission and applicable legal review | Open |

Store evidence references, date observed, scope, confidence and reviewer in `research/decisions/`. Do not collect payment credentials. If permission is unavailable, use manual permitted exports, own transaction records and synthetic experiments, without circumventing access controls.

Public starting point: https://www.crowdvolt.com/ . No endpoint or universal cutoff is asserted.
