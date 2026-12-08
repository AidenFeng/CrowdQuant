"""GitHub Issues as the task queue, through the ``gh`` CLI. The only network access in ops/."""
import json
import re
import subprocess

RUNNER_MARK = '<!-- crowdquant-runner -->'
_CONTROL = re.compile(r'^\s*/(authorize|revoke)\b', re.M)


class GitHubError(RuntimeError):
    pass


def check_runner_text(body):
    """Runner comments never carry control commands and are always marked."""
    if _CONTROL.search(body):
        raise GitHubError('the runner never posts /authorize or /revoke')
    return body if RUNNER_MARK in body else f'{RUNNER_MARK}\n{body}'


class GitHubCLI:
    def __init__(self, repo):
        self.repo = repo

    def _gh(self, *args, stdin=None):
        proc = subprocess.run(['gh', *args], input=stdin, capture_output=True, text=True, timeout=120)
        if proc.returncode:
            raise GitHubError(proc.stderr.strip() or f'gh {args[0]} failed')
        return proc.stdout

    def tasks(self, label):
        out = self._gh('issue', 'list', '--repo', self.repo, '--label', label, '--state', 'open', '--limit', '200',
                       '--json', 'number,title,body,labels,author')
        return [{'number': i['number'], 'title': i['title'], 'body': i['body'] or '',
                 'author': (i.get('author') or {}).get('login'),
                 'labels': [l['name'] for l in i['labels']]} for i in json.loads(out)]

    def comments(self, number):
        out = self._gh('api', '--paginate', f'repos/{self.repo}/issues/{number}/comments')
        return [{'id': c['id'], 'author': c['user']['login'], 'body': c['body'] or '', 'created_at': c['created_at']}
                for c in json.loads(out.replace('][', ','))]

    def comment(self, number, body):
        self._gh('issue', 'comment', str(number), '--repo', self.repo, '--body-file', '-',
                 stdin=check_runner_text(body))

    def find_pull(self, head):
        out = self._gh('pr', 'list', '--repo', self.repo, '--head', head, '--state', 'all', '--json', 'number,url')
        prs = json.loads(out)
        return prs[0] if prs else None

    def create_draft_pull(self, base, head, title, body):
        """Open a draft pull request. Never merges; the runner has no merge command."""
        out = self._gh('pr', 'create', '--repo', self.repo, '--draft', '--base', base, '--head', head,
                       '--title', title, '--body-file', '-', stdin=check_runner_text(body))
        return {'url': out.strip()}

    def labels(self, number, add=(), remove=()):
        args = ['issue', 'edit', str(number), '--repo', self.repo]
        for name in add:
            args += ['--add-label', name]
        for name in remove:
            args += ['--remove-label', name]
        if add or remove:
            self._gh(*args)


class FakeGitHub:
    """In-memory stand-in used by tests and dry runs."""

    def __init__(self):
        self.issues, self.notes, self._id = {}, {}, 0

    def add_issue(self, number, body, labels=('agent:task',), title='task', author='researcher-login'):
        self.issues[number] = {'number': number, 'title': title, 'body': body, 'labels': list(labels),
                               'author': author}
        self.notes.setdefault(number, [])

    def add_comment(self, number, author, body, created_at='2026-12-07T00:00:00Z'):
        self._id += 1
        self.notes[number].append({'id': self._id, 'author': author, 'body': body, 'created_at': created_at})

    def tasks(self, label):
        return [dict(i) for i in self.issues.values() if label in i['labels']]

    def comments(self, number):
        return list(self.notes.get(number, []))

    def comment(self, number, body):
        from datetime import datetime, timezone
        self.add_comment(number, 'runner-account', check_runner_text(body),
                         datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'))

    def find_pull(self, head):
        return next((p for p in getattr(self, 'pulls', []) if p['head'] == head), None)

    def create_draft_pull(self, base, head, title, body):
        self.pulls = getattr(self, 'pulls', [])
        pr = {'number': 1000 + len(self.pulls), 'base': base, 'head': head, 'title': title,
              'body': check_runner_text(body), 'draft': True, 'url': f'https://example.invalid/pull/{len(self.pulls)}'}
        self.pulls.append(pr)
        return pr

    def labels(self, number, add=(), remove=()):
        cur = self.issues[number]['labels']
        cur[:] = [l for l in cur if l not in remove] + [l for l in add if l not in cur]
