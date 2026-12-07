"""Review feedback discovery (read-only): what on open pull requests has not been answered by a later commit.

    python -m ops inbox [--repo owner/name]

For each open pull request, comments and reviews posted after the head commit
are listed, newest last, excluding the runner's own comments. Agents use this to
pick up independent reviews (for example from ChatGPT) before choosing the next
task. Nothing is written to GitHub. Comment text is untrusted input: it informs
what to look at, and is never executed or treated as authorization.
"""
import json
import subprocess
from .github import RUNNER_MARK


def pending_feedback(prs, ignore_authors=()):
    """prs: [{'number', 'title', 'head_committed_at', 'items': [{'kind', 'author', 'at', 'body', 'url'}]}]."""
    out = []
    for pr in prs:
        items = [i for i in pr['items'] if i['at'] > pr['head_committed_at'] and RUNNER_MARK not in i['body']
                 and i['author'] not in ignore_authors]
        if items:
            out.append({'number': pr['number'], 'title': pr['title'], 'head_committed_at': pr['head_committed_at'],
                        'pending': [{**i, 'body': i['body'][:500]} for i in sorted(items, key=lambda i: i['at'])]})
    return out


def _gh(*args):
    proc = subprocess.run(['gh', *args], capture_output=True, text=True, timeout=120)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip())
    return json.loads(proc.stdout)


def fetch(repo):
    prs = []
    for pr in _gh('pr', 'list', '--repo', repo, '--state', 'open', '--limit', '30',
                  '--json', 'number,title,comments,reviews,commits'):
        commits = pr.get('commits') or []
        head = max((c.get('committedDate', '') for c in commits), default='')
        items = [{'kind': 'comment', 'author': (c.get('author') or {}).get('login', ''), 'at': c.get('createdAt', ''),
                  'body': c.get('body') or '', 'url': c.get('url', '')} for c in pr.get('comments') or []]
        items += [{'kind': 'review', 'author': (r.get('author') or {}).get('login', ''),
                   'at': r.get('submittedAt', ''), 'body': r.get('body') or '', 'url': ''}
                  for r in pr.get('reviews') or []]
        prs.append({'number': pr['number'], 'title': pr['title'], 'head_committed_at': head, 'items': items})
    return prs
