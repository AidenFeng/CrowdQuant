"""Hash-chained, append-only JSON Lines files.

Each line written here carries ``_prev_sha256`` (SHA-256 of every byte before
the line) and ``_sha256`` (SHA-256 of the line's canonical content without
those two fields). Reading verifies both, so editing, deleting or reordering
any earlier line is detected, including lines written before chaining was
introduced, which are accepted only as a prefix. Removing the newest lines
(truncation) cannot be detected from the file alone; compare with a committed
head digest or Git history. Introduced by the PR-19 validation (C-4, C-11, C-14).
"""
from pathlib import Path
import hashlib
import json
from .evidence import canonical_json

CHAIN_FIELDS = ('_prev_sha256', '_sha256')


class ChainError(ValueError):
    pass


def _digest(body):
    return hashlib.sha256(canonical_json(body).encode()).hexdigest()


def read_chained(path):
    """Return (rows, head) where rows is a list of (line_number, body) and head is the running digest."""
    path = Path(path)
    running, rows, chained = hashlib.sha256(), [], False
    if not path.exists():
        return rows, running.hexdigest()
    for n, raw in enumerate(path.read_bytes().splitlines(keepends=True), 1):
        if raw.strip():
            try:
                d = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ChainError(f'{path}:{n}: not valid JSON ({exc.msg})') from None
            if not isinstance(d, dict):
                raise ChainError(f'{path}:{n}: not a JSON object')
            if '_sha256' in d:
                chained = True
                if d.get('_prev_sha256') != running.hexdigest():
                    raise ChainError(f'{path}:{n}: hash chain broken (earlier lines edited, deleted or reordered)')
                body = {k: v for k, v in d.items() if k not in CHAIN_FIELDS}
                if _digest(body) != d['_sha256']:
                    raise ChainError(f'{path}:{n}: line content does not match its hash')
                d = body
            elif chained:
                raise ChainError(f'{path}:{n}: unchained line after chained lines')
            rows.append((n, d))
        running.update(raw)
    return rows, running.hexdigest()


def append_chained(path, bodies):
    """Append bodies (JSON-serializable dicts) as chained lines. Returns the new head digest."""
    path = Path(path)
    _, _ = read_chained(path)                       # refuse to extend a broken chain
    data = path.read_bytes() if path.exists() else b''
    if data and not data.endswith(b'\n'):
        raise ChainError(f'{path} does not end with a newline; refusing to append')
    running = hashlib.sha256(data)
    lines = []
    for body in bodies:
        body = json.loads(canonical_json(body))
        line = json.dumps({**body, '_prev_sha256': running.hexdigest(), '_sha256': _digest(body)},
                          sort_keys=True) + '\n'
        running.update(line.encode())
        lines.append(line)
    if lines:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as f:
            f.write(''.join(lines))
    return running.hexdigest()
