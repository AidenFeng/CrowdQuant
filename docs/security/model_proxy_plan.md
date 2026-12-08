# Model credential proxy: implementation plan

**Status: plan only.** Nothing in this document is implemented, and nothing here authorizes creating or using a credential, widening network access, or enabling the Claude Code executor. Each of those needs explicit owner approval at the step marked **(approval)**. The design it implements is `docs/claude_executor.md` section 5.

## 1. Goal and non-goals

**Goal.** A sandboxed development session can call the model API without ever holding the API key. Its only network destination is a runner-side proxy on loopback, and spending is bounded per task, independently of the client.

**Non-goals.**
- No credential for GitHub, data sources or anything other than the model API.
- No general HTTP proxy and no domain allowlist beyond the one model API host.
- No proxy for validation or export: both stay fully offline.
- No activation. The executor stays `enabled = false` after every step below until the separate approval in step 8.

## 2. Threat model

| Threat | Control |
|---|---|
| Session reads the API key | The key never enters the sandbox: it is held by the proxy process, which runs as the runner user outside the sandbox, and the session's environment has only a per-task token |
| Session exfiltrates data over the network | Seatbelt denies all network except outbound TCP to `localhost:<proxy port>` (implemented and tested, `tests/test_isolation_macos.py`). The proxy forwards only to one fixed upstream host and path |
| Session uses the proxy as a general relay | The upstream host, scheme, port and path are fixed constants. Request bodies must parse as the model API's message request; other methods and paths are rejected (fail closed) |
| Stolen or replayed task token | Token is 256-bit random, bound to one task attempt, valid only while that attempt's lease is held, and revoked at the end, on `/revoke` and on timeout. The proxy compares tokens in constant time |
| Runaway spending | Per-task budget enforced by the proxy from the response's usage fields (tokens × configured prices), plus a request-count limit and a wall-clock limit. Exceeding any of them closes the token. The API key itself has a provider-side monthly spending cap **(approval)** |
| Key leaks into logs or artifacts | The proxy logs request ids, sizes, status and usage only; never headers or bodies. A test greps logs and the audit for the key fixture and for `Authorization` |
| Another local process uses the proxy | Binds 127.0.0.1 only, on a random port per task; every request needs the task token. A dedicated runner user limits which local processes exist |
| Proxy crash leaves a session hanging | The supervisor treats a dead proxy as a stopped step (`model_unavailable`); the session's network attempts fail closed |

Residual risks:
- A session can still send repository content to the model provider, which is the purpose of the executor; the spec's `paths` and the inspection after the session limit what can change, not what is read.
- The provider-side cap is outside this repository's control.

## 3. Components

1. **`ops/modelproxy.py`**: a standard-library HTTP server (`http.server` with `ThreadingHTTPServer`) on `127.0.0.1:0`.
   - `POST /v1/messages` only. It forwards to `https://<fixed model API host>/v1/messages` with `urllib.request` and a pinned TLS context (system trust store, hostname verification).
   - Streaming responses are passed through chunk by chunk, with usage accounted at the end.
   - State: one `TaskGrant(token_hash, issue, attempt, budget_usd, max_requests, expires_at)` per running task.
   - `grant()`, `revoke()` and `usage()` are called by the runner in-process, not over HTTP.
2. **Key loading.** The key is read once at runner start from the macOS Keychain (generic password, account `crowdquant-model-proxy`, accessible only to the runner user). On other platforms it is read from a file under `~/.crowdquant/` with mode 0600; preflight checks the permissions. The key is never accepted in `runner.toml`, the environment of a task or a command-line argument.
3. **Executor configuration.** `network` becomes `false`, `true` or `"proxy"`.
   - `load_config` rejects `true` for development executors once the proxy exists, so that the unrestricted mode can no longer be configured.
   - `"proxy"` makes the runner start a grant and pass `network=<port>` to `Isolation.wrap`. The session's environment gets `ANTHROPIC_BASE_URL=http://127.0.0.1:<port>` and `ANTHROPIC_AUTH_TOKEN=<task token>`; the exact variable names are to be checked against the Claude Code documentation at implementation time.
   - The proxy settings (host, prices, per-task caps) are part of `policy_sha256`, so a signed task authorizes them.
4. **Supervisor integration.**
   - The grant is created after the self-test and before the session starts. It is revoked in a `finally` block after the session step, before export.
   - `/revoke`, lease loss and deadlines revoke it immediately.
   - Usage is written to the audit log (`model_usage`) and the run artifact.
5. **Preflight.**
   - FAIL if a development executor is enabled without proxy mode.
   - FAIL if the key store is missing or readable by others when proxy mode is configured.
   - WARN, as today, while the executor is disabled.

## 4. Tests (harmless fixtures only)

No test uses a real key, contacts a real host or reads the Keychain item. The upstream is a local fake HTTPS server with a self-signed certificate that is trusted only in the test's TLS context.

- Forwarding: the fake upstream receives the fixture key, and the sandboxed client never sees it. The test inspects the client's environment, the proxy logs and the audit.
- Rejection: wrong token, expired token, revoked token, other paths, other methods, oversized bodies and a non-JSON body are all refused.
- Budget: usage from fake responses reaches the cap, the next request is refused and the token is closed. Covered for streaming and non-streaming.
- Egress, on macOS in the real sandbox: the session reaches the proxy port and is blocked from a second loopback listener and from DNS.
- Lifecycle: the grant is revoked on session end, `/revoke`, lease loss and timeout, and is absent during export and validation.
- Configuration: `network = true` is refused for development executors; `"proxy"` changes `policy_sha256`.
- Log hygiene: no `Authorization` header and no key fixture in any log line.

## 5. Rollout, with approvals

1. Implement sections 3 and 4 behind the disabled executor, in a focused pull request, with tests only. *(No approval needed beyond normal review; no credential involved.)*
2. Independent review of that pull request.
3. **(approval)** The owner creates a dedicated model API key in a separate workspace or project, sets a monthly spending cap and stores it in the runner user's Keychain. The agent never handles the key.
4. **(approval)** The owner runs `python -m ops preflight` on the Mac mini and confirms the key-store checks.
5. **(approval)** One supervised task with the executor enabled in a local, uncommitted configuration, `max_budget_usd` 2, on a harmless documentation task. The owner reviews the audit, usage and diff.
6. Fix findings and repeat steps 2 and 5 as needed.
7. Rotate the key if anything unexpected appears in the logs.
8. **(approval)** Enable the executor in a pull request of its own (`docs/claude_executor.md` activation checklist).

## 6. Open questions for the owner

- Which provider account and workspace hold the key, and what monthly cap?
- Should the per-task budget be in dollars (requires a price table in the policy) or in tokens?
- Is a dedicated macOS user for the runner available before step 5? The plan assumes it.
