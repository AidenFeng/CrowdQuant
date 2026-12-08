# Authenticated approvals

Promotion, champion retirement and rollback each require a human approval signed with an SSH key (issue #24). Implementation: `crowdquant/signing.py`; allowed keys: `config/allowed_signers`.

## Threat model

| Actor | Can | Cannot (with this control) |
|---|---|---|
| Agent (Claude Code, ChatGPT-driven automation) on the same machine and GitHub account | Edit code, write registry lines, open PRs, apply labels, comment | Produce a valid signature, if the approver key is unavailable to it |
| Anyone with write access to the repository | Edit `config/allowed_signers` | Use a key it added in the same change: CI re-verifies every signed registry line against the signer list of the PR base, and fails a PR that changes `config/allowed_signers` together with any other file |

GitHub labels, reviews and comments cannot distinguish the human from an agent that shares the account, so they are never treated as authorization. The signature is only as strong as the key's isolation. Use one of:

- a FIDO security key (`ssh-keygen -t ed25519-sk`), which needs a physical touch per signature (recommended), or
- an `ed25519` key with a passphrase that is not loaded into an ssh-agent reachable by agent sessions.

Agents must never create, read, unlock or use the approver key. Tests use ephemeral keys generated in temporary directories.

## Setup (human, once)

```sh
ssh-keygen -t ed25519-sk -C "crowdquant-approver" -f ~/.ssh/crowdquant_approver
echo "researcher namespaces=\"crowdquant-approval\" $(cut -d' ' -f1,2 ~/.ssh/crowdquant_approver.pub)" >> config/allowed_signers
```

Commit the change to `config/allowed_signers` yourself, in a PR of its own. Until a key is added, no promotion, retirement or rollback can be approved.

## Signing a promotion

```python
from crowdquant.governance import ExperimentRegistry, ModelRegistry, PromotionGate, HumanApproval
models = ModelRegistry('research/registry/models.jsonl', ExperimentRegistry())
gate = PromotionGate('EXP-0123', True, True, True, True, ('research/experiments/EXP-0123.md',))
approval = HumanApproval('Researcher', '2027-01-15T12:00:00Z', 'Reviewed holdout and risk report', 'ADR-0012',
                         principal='researcher')
payload = models.approval_payload('promote', approval, **models.promotion_subject('M7-v2', gate))
```

Write `crowdquant.signing.payload_bytes(payload)` to `payload.json`, read it, then sign:

```sh
ssh-keygen -Y sign -f ~/.ssh/crowdquant_approver -n crowdquant-approval payload.json
```

Pass the contents of `payload.json.sig` as `signature=`. The registry rebuilds the payload and verifies it with `ssh-keygen -Y verify`. A signature for one model, gate, statement or action does not verify for any other.

## Re-verification in CI (#34)

`python -m crowdquant.integrity check --since <base>` runs on every push and pull request. For each line of `research/registry/models.jsonl`:

- every `champion` line, and every retirement or rollback of a champion, must carry `approval`, `approval_action` and `approval_subject`, and `approval_authenticated: true`;
- the signature is re-verified with `ssh-keygen -Y verify` against `config/allowed_signers` **read from `<base>`** (`git show <base>:config/allowed_signers`), not from the working tree, and with `-Overify-time` set to the signed `approved_at`;
- a champion retired by the promotion of its successor needs no own approval, but the successor's verified champion line must follow it with the same timestamp.

A pull request that changes `config/allowed_signers` must change nothing else, so a new key is reviewed before anything can use it. Pushes to development branches use the previous commit as `<base>`, which is weaker; the pull request check against `main` is the control. Without `--since`, the working-tree list is used.

**Retiring a key.** Do not delete it: add `valid-before="YYYYMMDD"` to its line, so the approvals it made while valid still verify. Removing a key invalidates its past approvals and fails CI.

**Limitation.** All of this depends on `main` itself being protected. Until branch protection requires pull requests and this check (proposed in PR #35, `docs/security/public_readiness.md`), an account with push access can change `main` directly.
