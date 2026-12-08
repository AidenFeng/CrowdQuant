# CrowdVolt market data access: investigation record

Date: 2026-12-08 (UTC). Status: **blocked at the permission gate.** No endpoint has been identified, verified or called. Extends [ADR-0002](../decisions/0002_phase0_public_desk_review.md) and [ADR-0003](../decisions/0003_phase0_1_feasibility_assessment.md) section 6.

## Summary

The task was to identify CrowdVolt's native market data interfaces, including:
- event discovery;
- event and ticket-tier identifiers;
- order books with price levels and quantities;
- WebSocket or SSE updates;
- source timestamps, sequence numbers, authentication and rate limits.

It was to proceed only where permitted, without guessing endpoints or bypassing restrictions. **The permission check failed, so no endpoint work was done.** Every item in that list is therefore **unverified**. This document records the evidence for that decision and what would unblock it.

## What was done (complete list of network actions)

| # | Action | Purpose | Result |
|---|---|---|---|
| 1 | Web search: "CrowdVolt API developer documentation" | Look for a documented public or partner API | No CrowdVolt result. Every hit was an unrelated company with a similar name (Crowdtilt, CrowdTwist, CrowdRiff, CrowdPower, Crowd Valley) |
| 2 | One `GET https://www.crowdvolt.com/robots.txt` | Read the site's crawler policy | Retrieved; see below |
| 3 | One `GET` each for `https://www.crowdvolt.com/terms` and `/terms-of-service` (user-initiated fetcher) | Read the Terms of Service | `/terms`: HTTP 404. `/terms-of-service`: HTTP 200, but the content is rendered client-side. Only the title "Terms of Service \| CrowdVolt" and a skip link were readable, with no terms text |

No event, listing, search, checkout, account or API URL was requested. No browser automation (Playwright, headless Chrome) was pointed at the site. No credentials were used, no data was stored, and nothing was polled.

## Evidence

### robots.txt (retrieved 2026-12-08)

The file changed since ADR-0002. It now names specific crawlers and allows each of them site-wide except `/rewind`. Among them:
- search engines: Googlebot, Bingbot, DuckDuckBot and Applebot;
- AI search, assistant and training agents, including OAI-SearchBot, ChatGPT-User, GPTBot, ClaudeBot, Claude-SearchBot, Claude-User, PerplexityBot, CCBot and meta-externalagent;
- link-preview bots.

The final group is unchanged in effect, quoted verbatim:

```
# Block every other crawler (generic scrapers)
User-agent: *
Disallow: /
```

Interpretation:
- The allowances are for indexing, assistant answers and link previews by those named operators.
- A research collector, whether a script, Playwright or headless Chrome, is not one of the named agents, so it falls under `User-agent: *` and is disallowed everywhere. The comment says this is intended.
- `robots.txt` is not the Terms of Service. A named allowance is not a grant of a data-use right.

### Terms of Service

They are still unreadable by a non-browser reader. This is the same failure ADR-0003 recorded twice. Their data-use clauses are unknown: automated access, scraping, research use, commercial use and API use. Rendering the page with a headless browser to get around this would itself be automated access by an agent that `robots.txt` disallows, so it was not done.

### Project rules that apply

- AGENTS.md: "Data permission, platform rules, limits and applicable legal requirements precede collection and execution. No anti-bot bypass, hidden endpoints, ...".
- ADR-0003 section 6: "Undocumented or internal endpoints: Not permitted".
- Owner instruction for this work: no unauthorized market data collection.

## Why the requested method is not permitted now

Recording a site's own network requests is either automated access or a way to discover endpoints:
- Playwright is automated access and is disallowed by `robots.txt`.
- Browser developer tools in a normal session discover endpoints. Those endpoints are the site's internal, undocumented interfaces, so cataloguing and calling them is the "hidden endpoints" case that AGENTS.md prohibits, whoever opens the developer tools.

This holds until either of two things happens:
- CrowdVolt documents a public or partner interface;
- CrowdVolt grants written permission that covers the use.

The Terms might permit more or less than this. Because they are unread, the conservative reading applies.

## Endpoint inventory

| Item | Status |
|---|---|
| Event discovery endpoint | Not investigated (blocked) |
| Event and ticket-tier identifiers | Not investigated (blocked) |
| Bid and ask order book, levels and quantities | Not investigated (blocked) |
| Update mechanism (polling, WebSocket, SSE) | Not investigated (blocked) |
| Source timestamps, sequence numbers | Not investigated (blocked) |
| Authentication | Not investigated (blocked) |
| Documented rate limits | None found; no documentation exists to state them |

No request examples are given, because no endpoint is verified or permitted. Listing guessed paths would violate the task's own constraint.

## What unblocks this (owner actions)

1. **Read the Terms of Service in a normal browser.** Record the clauses on automated access, scraping, data mining, API use, research and commercial use, and seller cancellation penalties, with the "last updated" date, in ADR-0003's open question Q1. Only a human can do this step.
2. **Request written data access from CrowdVolt** (ADR-0003 Q7). A draft is below. Sending it is the owner's decision: it discloses the project to the platform.
3. If permission is granted, record the grant in the project and register the investigation as an experiment before collecting anything. A grant record covers its scope, rate limits, retention, the identifying `User-Agent` and contact. The investigation protocol is below.

### Draft permission request (not sent)

> Subject: Research data access request: CrowdVolt order-book data
>
> Hello CrowdVolt team,
>
> I am an independent researcher studying price formation in secondary event-ticket markets. I would like to ask whether CrowdVolt offers, or would permit, read-only programmatic access to public market data: event and ticket-tier listings, best bid and ask with quantities, and timestamps. The data would be used for non-commercial research.
>
> I would follow any rate limits, identification, retention and attribution terms you set, would not place or modify orders programmatically, and would not collect personal data. If you have a documented API or a preferred data-sharing arrangement, I would be glad to use it.
>
> Thank you for considering this.

### Protocol once permission exists

To be registered before any request:
- Use only the interface and scope named in the grant, with an identifying `User-Agent` and contact.
- Make single requests, not polling, to document schemas, honoring the granted limits.
- Sanitize responses before committing them: remove user identifiers, order ids linked to people, tokens and cookies.
- Record the source timestamp, the observation timestamp and any sequence number per message, to support the replay data contract (`docs/data_contract.md`).
- Store schemas and request examples here. Raw data follows the retention terms of the grant and the `authorized_live` adapter's permission check.

## Negative results

- No documented public or partner CrowdVolt API was found by web search, which is consistent with ADR-0002 and ADR-0003.
- The Terms of Service remain unreadable without a browser: the third failed attempt across ADR-0002, ADR-0003 and this record. This desk method cannot answer the permission question.
- `robots.txt` now welcomes named search and AI agents. This might look like a loosening, but it does not change the position for generic collectors.
