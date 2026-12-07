"""Authenticated human approvals with SSH signatures (issue #24).

An approval signs a canonical JSON payload naming the action, the model, the
experiment and the hashes of the artifacts being approved. The signature is made
by the human with their own SSH key:

    python -m crowdquant.signing payload approval_request.json > payload.json
    ssh-keygen -Y sign -f ~/.ssh/<your key> -n crowdquant-approval payload.json   # writes payload.json.sig

and verified here against ``config/allowed_signers`` (OpenSSH allowed-signers
format) with ``ssh-keygen -Y verify``. Agents never create, read or use the key.
Threat model and setup: docs/approvals.md. Security rests on the key being
unavailable to agents (passphrase not cached in an agent-reachable ssh-agent, or
a FIDO ``sk-ssh-ed25519`` key that requires a touch).
"""
from pathlib import Path
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from .evidence import canonical_json

NAMESPACE = 'crowdquant-approval'
DEFAULT_ALLOWED_SIGNERS = Path('config/allowed_signers')


class SignatureError(ValueError):
    pass


def payload_bytes(payload):
    return (canonical_json(payload) + '\n').encode()


def _ssh_keygen():
    exe = shutil.which('ssh-keygen')
    if not exe:
        raise SignatureError('ssh-keygen not found; cannot verify approvals')
    return exe


def allowed_principals(allowed_signers):
    path = Path(allowed_signers)
    if not path.exists():
        return []
    return [line.split()[0] for line in path.read_text(encoding='utf-8').splitlines()
            if line.strip() and not line.lstrip().startswith('#')]


def _verify_time(when):
    """ssh-keygen ``verify-time`` (UTC) for an ISO timestamp or datetime."""
    from datetime import datetime, timezone
    if isinstance(when, str):
        when = datetime.fromisoformat(when.replace('Z', '+00:00'))
    if when.tzinfo is None:
        raise SignatureError('verify time must be timezone-aware')
    return when.astimezone(timezone.utc).strftime('%Y%m%d%H%M%SZ')


def verify(payload, signature, principal, allowed_signers=DEFAULT_ALLOWED_SIGNERS, at=None):
    """Raise SignatureError unless ``signature`` is a valid signature of ``payload`` by ``principal``.

    ``at`` (the signed ``approved_at``) checks key validity at signing time, so a retired key kept in
    allowed_signers with ``valid-before`` still verifies the approvals it made while valid.
    """
    if not signature or not principal:
        raise SignatureError('approval is not signed')
    if principal not in allowed_principals(allowed_signers):
        raise SignatureError(f'{principal!r} is not in {allowed_signers}')
    with tempfile.TemporaryDirectory() as tmp:
        sig = Path(tmp) / 'approval.sig'
        sig.write_text(signature if signature.endswith('\n') else signature + '\n', encoding='utf-8')
        proc = subprocess.run([_ssh_keygen(), '-Y', 'verify', '-f', str(allowed_signers), '-I', principal,
                               '-n', NAMESPACE, '-s', str(sig)]
                              + ([f'-Overify-time={_verify_time(at)}'] if at is not None else []),
                              input=payload_bytes(payload),
                              capture_output=True, timeout=30)
    if proc.returncode != 0:
        raise SignatureError('signature does not verify: ' + proc.stderr.decode(errors='replace').strip())
    return True


def main(argv=None):
    p = argparse.ArgumentParser(description='Approval payloads for SSH signing (no keys are handled here)')
    sub = p.add_subparsers(dest='command', required=True)
    pay = sub.add_parser('payload', help='Print the canonical payload to sign from a JSON request file')
    pay.add_argument('request', type=Path)
    args = p.parse_args(argv)
    payload = json.loads(args.request.read_text(encoding='utf-8'))
    sys.stdout.buffer.write(payload_bytes(payload))


if __name__ == '__main__':
    main()
