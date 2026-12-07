# ADR-0002 — Phase 0 public desk review of CrowdVolt policy pages

Date observed: 2026-12-07 (UTC). Status: evidence record, partial; pending researcher review. Reviewer: unassigned.

Scope: manual reading of public CrowdVolt help-center pages and `robots.txt` only. No event pages, listings, prices, APIs, endpoints or logged-in content were accessed, and no market data was collected. Quotes below are verbatim from the pages on the access date; help-center examples are illustrative and are not a verified fee schedule.

## Sources

| URL | Result |
|---|---|
| https://www.crowdvolt.com/help_center | Loaded. No last-updated date. |
| https://www.crowdvolt.com/help_center/general/fees-work-how | Loaded. No last-updated date. |
| https://www.crowdvolt.com/help_center/general/buying-held-tickets | Loaded. No last-updated date. |
| https://www.crowdvolt.com/robots.txt | Loaded (text/plain). |
| https://www.crowdvolt.com/terms_of_service | HTTP 200, but body text did not render for a non-browser reader (title only). **Not read.** |
| https://www.crowdvolt.com/terms_of_service/privacy_policy | Same as above. **Not read.** |

## Findings

**F1 — Automated access (high confidence for robots.txt; Terms unread).** `robots.txt` allows a list of named search, AI and link-preview agents (except `/rewind`) and ends with:

```
# Block every other crawler (generic scrapers)
User-agent: *
Disallow: /
```

Implication: a CrowdQuant-operated collector is not among the allowed agents. Automated collection from the website is treated as **not permitted** unless written permission or an official data channel is obtained. `robots.txt` is a crawler directive, not the Terms; the Terms may impose additional restrictions and must be read before any decision.

**F2 — Fee display (medium confidence).** "The buyer pays your listing price plus a buyer fee, shown as all-in pricing on the event page and broken down again at checkout." Seller receives "your listing price minus a seller fee, which is deducted from your payout after the sale and shown to you at the time of listing." Examples use $2 buyer and $2 seller fees on a $50 listing; no percentage or schedule is stated. "There are no additional fees charged at any stage." Taxes: not stated. Implication for the data contract: displayed event-page prices are all-in buyer prices; the V0 `bid`/`ask` before-fee basis requires the fee breakdown per quote, which is not observable from the event page alone. The FO-001 "$5" observation remains unverified and is not contradicted or confirmed as a universal schedule.

**F3 — Bid authorization (medium confidence; help-center teaser only).** "The charge is an authorization held by your bank... You will only be charged if the offer is filled." Supports the charter's worst-case-spend basket constraint. Matching priority and who accepts remain unverified.

**F4 — Delivery and holding (medium confidence).** "Most tickets are transferred instantly after purchase. In other cases, sellers have up to 24 hours to complete the transfer." Held QR tickets unlock "1 hour before doors open, in the venue's local time." Held tickets can be relisted ("Yes, just head over to the event page and list your ticket for sale!"). Implication: delivery lag and the 1-hour pre-doors unlock are candidate inputs to `T_eff`; neither is a trading cutoff. No trading cutoff rule was found.

**F5 — Finality and payout (low–medium confidence; teaser only).** "All CrowdVolt sales are final. You may be penalized in line with CrowdVolt's Terms of Service if you cancel a sale." Payout "varies by event. In most cases, your funds are released after a 48-hour review period." Relevant to inventory-lab capital lock-up assumptions.

## Decision

1. No automated data collection from CrowdVolt is permitted in this project at present (consistent with AGENTS.md and the Phase 0 exit gate).
2. Remaining permitted Phase 0 paths: researcher reads the Terms of Service and Privacy Policy in a normal browser and records verbatim excerpts here; written data-access request to CrowdVolt; manual, prospective field-journal entries; the researcher's own transaction records; synthetic experiments.
3. No change to code, schema or governance settings.

## Open items

- Read Terms of Service and Privacy Policy (automated access, research use, commercial resale, cancellation penalties, last-updated dates).
- Read the help-center FAQ pages on offer charges, payout timing, seller cancellation and event cancellation.
- Determine whether event-level trading cutoffs are published and where.
- Decide whether to request written data access from CrowdVolt.
