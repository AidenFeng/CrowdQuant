# ADR-0003 — Phase 0.1 market structure feasibility assessment

Date observed: 2026-12-07 (UTC). Status: evidence record and research decision; pending researcher review. Reviewer: unassigned.

Scope: extends [ADR-0002](0002_phase0_public_desk_review.md) with ten further public CrowdVolt help-center articles and a second, unsuccessful attempt to read the Terms of Service and Privacy Policy. Only public help pages were read. No event pages, listings, prices, search results, APIs or logged-in pages were opened, and no market data was collected. Quotes are verbatim on the access date; no article showed a last-updated date.

Evidence class for every item below: **platform documentation (public help center)**. This is not a verified observation of market behavior, and help-center text may be incomplete, outdated or overridden by the Terms of Service.

## 1. Order semantics

| Claim | Verbatim evidence | Source path |
|---|---|---|
| Two order types: listings at an ask, and offers (bids) | "Sellers list their tickets at an asking price or can instantly sell to an available buyer." "Buyers can either place an offer at their preferred price or purchase a ticket immediately at the seller's asking price." | `/help_center/buying/crowdvolt-work-how` |
| Offers are filled when a seller chooses to accept | "You will only be charged if the offer is filled (meaning a seller chooses to sell at your price)." | `/help_center/question/made-bid-why-charged` |
| Offers are card authorizations that expire or can be cancelled | "The charge is an authorization held by your bank." "...the authorization will be released when your offer expires, or if you cancel it first." | same |
| Offers can be deleted before a transaction; completed offers are binding | "You may delete your offer at any point (before a transaction takes place)" "once completed, offers are binding and final." | `/help_center/buying/make-offer-below-asking-price` |
| Matching priority (price/time), partial fills, offer expiry duration | Not stated | — |

Implications: (a) A crossed book is not documented as auto-matching; bids appear to be accepted at the seller's discretion. The V0 rejection of crossed books stays, but the reason is now "semantics unverified" rather than "impossible". (b) A disappearing offer can mean a fill, a cancellation, or an expiry, so the AGENTS.md rule that disappearance is not a trade is directly supported. (c) Outstanding offers commit card authorization, which justifies counting them at full notional in basket risk (already implemented in `risk.py`).

## 2. Trading cutoffs and delivery

| Claim | Verbatim evidence | Source path |
|---|---|---|
| Delivery window | "all transactions must be fulfilled within 24 hours" "(unless there is an applicable delivery delay)" | `/help_center/selling/ticket-delivery-deadlines` |
| Faster delivery near the event | "if the sale happens within 24 hours of the event, transfer is expected on a quicker schedule." | `/help_center/question/tickets-when-will` |
| Organizer release delays | "Occasionally, transfers may be delayed if tickets haven't yet been released by the event organizer." | same |
| Held QR tickets unlock 1 hour before doors | "1 hour before doors open, in the venue's local time." | `/help_center/general/buying-held-tickets` (ADR-0002) |
| Platform trading cutoff relative to doors or event start | **Not stated in any article read** | — |

Decision: no universal trading cutoff can be asserted. Event-specific cutoffs must be recorded per event with source, observation time and confidence, and interval-censored when only "last seen open" and "first seen closed" are known. This is the purpose of the cutoff evidence registry (`crowdquant/cutoffs.py`). The FO-001 recollection of "12:30 a.m." remains an unverified field report.

## 3. Transfer restrictions and custody

| Claim | Verbatim evidence | Source path |
|---|---|---|
| No custody; transfer happens on the original ticketing platform | "CrowdVolt does not custody any tickets" "tickets are sent between buyer and seller via the third-party platform/digital ticket wallet where originally sold" "(e.g., Ticketmaster)" | `/help_center/question/receive-ticket-after-purchase` |
| Relisting and gifting | "you can relist your ticket for sale on CrowdVolt or send to a friend!" | `/help_center/selling/need-cancel-purchase` |
| Name-on-ticket, provider-specific transfer limits (DICE, AXS, others) | Not stated | — |

Implication: transfer feasibility depends on the primary ticketing provider. Each ticket tier needs a `delivery_method` and `primary_provider` field (implemented as optional fields in the event registry), and transferability is unknown until verified per provider.

## 4. Fees and payouts

| Claim | Verbatim evidence | Source path |
|---|---|---|
| All-in buyer display; separate seller fee | See ADR-0002 F2 | `/help_center/general/fees-work-how` |
| Fee schedule, percentages, taxes | Not stated (examples only) | — |
| Payout timing | "your funds are released after a 48-hour review period" "For QR code tickets, funds become available within 48 hours after the event concludes." | `/help_center/question/paid-after-selling-ticket` |
| Long-dated payout restriction | "For events that are more than 100 days away, funds cannot be paid out until the event is within 100 days." | same |
| Discretionary delays | "withdrawal delays may occur for certain events or primary point-of-sale platforms due to security considerations, at the sole discretion of CrowdVolt." | same |

Implications: (a) Transaction costs must be recorded per observation from a receipt or checkout breakdown with an explicit evidence class; there is no schedule to apply. The transaction cost schema (`crowdquant/costs.py`) refuses to fill in missing fees. (b) Seller proceeds are not available until after the event in some cases, so any inventory simulation must lock capital until payout. Recycling sale proceeds within the same night is not supported by evidence.

## 5. Cancellation and finality

"All CrowdVolt sales are final." "You may be penalized in line with CrowdVolt's Terms of Service if you cancel a sale" "We'll offer the buyer replacement tickets or a full refund at our sole discretion." "You cannot change or cancel any orders after the sale is complete." (`/help_center/question/sold-tickets-need-cancel-sale`, `/help_center/selling/need-cancel-purchase`). The size of the seller penalty is defined in the Terms, which could not be read. Event cancellation and curtailment policy: article exists but was not read.

## 6. Permitted data access methods

| Method | Status |
|---|---|
| Automated website collection (any crawler, scraper or script) | **Not permitted.** `robots.txt` disallows unnamed agents site-wide (ADR-0002 F1). |
| Undocumented or internal endpoints | Not permitted (AGENTS.md). |
| Public or partner API | None documented in any page read. |
| Terms of Service data-use clauses | **Unknown.** The page did not render for a non-browser reader on two attempts; no workaround was used. |
| Manual observation by the researcher in a normal browser, recorded in the field journal | Permitted for personal research notes, subject to the Terms once read. Recorded with evidence class `manual_observation`. |
| Researcher's own order and transaction records (receipts, confirmation emails) | Permitted for the researcher's own data; strip personal identifiers. |
| Written data-sharing permission from CrowdVolt | Not requested yet. Would enable the `authorized_live` and `historical_import` adapters. |
| Synthetic data | Permitted; never mixed with other classes. |

## Decision

1. **Phase 0 exit gate is not met.** Unresolved: Terms of Service content, matching priority, event-specific cutoffs, fee schedule, provider transfer restrictions, data permission.
2. Phase 1 infrastructure proceeds **offline only**: synthetic, manual observation and historical import (of permissioned or own records) adapters. The authorized live adapter is an interface that refuses to run without a recorded permission grant and has no network implementation.
3. Trading cutoff is modeled as an event-specific, versioned, possibly interval-censored quantity; the effective deadline `T_eff` is the earliest applicable verified deadline known at time `t`, minus a documented safety buffer.
4. Seller payout lock-up and discretionary withdrawal delays are treated as capital constraints in inventory simulation.

## Negative results

- No published trading cutoff rule was found in eleven help articles. This is evidence against a universal deadline policy being documented, not evidence that none exists.
- No public API or data-access route was found.
- The Terms of Service could not be read with automated tools; this desk-review approach has failed for that document and a human reading is required.

## Open questions (for researcher)

Update 2026-12-08: Q1 and Q7 re-examined in [`research/data_access/crowdvolt_api.md`](../data_access/crowdvolt_api.md). robots.txt now names allowed search and AI agents, but still disallows every other crawler; the Terms are still unreadable without a browser. Both remain open and need the owner.


Q1 Terms of Service: automated access, research use, commercial resale, seller cancellation penalties. Q2 Matching priority and offer expiry duration. Q3 How trading closure appears on an event page (visible state, timestamp). Q4 Fee schedule from the researcher's own receipts. Q5 Transfer restrictions by primary provider (DICE, AXS, Ticketmaster, Eventbrite, Posh, others). Q6 Event cancellation and curtailment policy. Q7 Whether to request written data access.
