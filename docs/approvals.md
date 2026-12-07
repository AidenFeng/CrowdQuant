# Authenticated approvals

Promotion, champion retirement and rollback each require a human approval signed with an SSH key (issue #24). Implementation: `crowdquant/signing.py`; allowed keys: `config/allowed_signers`.

## Threat model

| Actor | Can | Cannot (with this control) |
|---|---|---|
| Agent (Claude Code, ChatGPT-driven automation) on the same machine and GitHub account | Edit code, write registry lines, open PRs, apply labels, comment | Produce a valid signature, if the approver key is unavailable to it |
| Anyone with write access to the repository | Edit `config/allowed_signers` | Do so unnoticed: the file is reviewed in the PR diff, and `integrity check` fails on rewritten registry history |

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
