"""python -m ops <command>: task runner and status (docs/autonomy.md)."""
from pathlib import Path
import argparse
import json
import sys
import time
from . import status, taskrunner
from .github import GitHubCLI


def main(argv=None):
    p = argparse.ArgumentParser(prog='python -m ops')
    p.add_argument('--config', type=Path, default=None)
    p.add_argument('--worker-id')
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('run-once', help='Recover, sync, and run at most one authorized task')
    loop = sub.add_parser('run', help='Repeat run-once')
    loop.add_argument('--interval', type=int, default=300)
    loop.add_argument('--max-passes', type=int, default=0)
    sub.add_parser('sync', help='Discover tasks and check authorization; run nothing')
    pay = sub.add_parser('authorization-payload',
                         help='Print the payload to review and SSH-sign, and its /authorize digest')
    pay.add_argument('issue', type=int)
    pay.add_argument('body', type=Path, help='file holding the issue body with the ```task block')
    pay.add_argument('--payload-only', action='store_true', help='print only the bytes to sign')
    fa = sub.add_parser('fetch-artifact', help='Download a result file a runner posted on an issue; verify sha256')
    fa.add_argument('issue', type=int)
    fa.add_argument('--path', help='artifact path as posted (default: the latest artifact)')
    fa.add_argument('--out', type=Path, help='write here (default: print to stdout)')
    ib = sub.add_parser('inbox', help='List review feedback newer than the head commit of each open PR (read-only)')
    ib.add_argument('--repo')
    pf = sub.add_parser('preflight', help='Read-only activation checks for this runner machine (docs/activation.md)')
    pf.add_argument('--offline', action='store_true', help='skip reading the authenticated GitHub login')
    sub.add_parser('audit', help='Verify the audit log hash chain')
    sub.add_parser('tasks', help='Print task states')
    st = sub.add_parser('status', help='Regenerate status/*.json')
    st.add_argument('--check', action='store_true')
    st.add_argument('--tasks-from-runner', action='store_true')
    args = p.parse_args(argv)

    if args.command == 'status':
        tasks = None
        if args.tasks_from_runner:
            tasks = _runner(args).export()
        problems = status.write(check=args.check, tasks=tasks)
        for x in problems:
            print('STALE', x)
        sys.exit(1 if problems else 0)
    cfg = _config(args)
    if args.command == 'preflight':
        from . import preflight
        text, failed = preflight.report(preflight.check(cfg, _config_path(args), offline=args.offline))
        print(text)
        sys.exit(1 if failed else 0)
    if args.command == 'inbox':
        from . import inbox
        print(json.dumps(inbox.pending_feedback(inbox.fetch(args.repo or cfg.repo)), indent=1))
        return
    if args.command == 'authorization-payload':
        from crowdquant.signing import payload_bytes
        spec = taskrunner.parse_spec(args.body.read_text(encoding='utf-8'))
        taskrunner.validate_spec(spec, cfg)
        payload = taskrunner.authorization_payload(cfg, args.issue, spec)
        if args.payload_only:
            sys.stdout.buffer.write(payload_bytes(payload))
        else:
            print(json.dumps(payload, indent=1, sort_keys=True))
            print(f'/authorize sha256:{taskrunner.record_hash(payload)}')
        return
    if args.command == 'fetch-artifact':
        meta, data = taskrunner.fetch_artifact(GitHubCLI(cfg.repo).comments(args.issue), cfg.runner_actors,
                                               args.path)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(data)
            print(json.dumps(meta, sort_keys=True), file=sys.stderr)
        else:
            sys.stdout.buffer.write(data)
        return
    if args.command == 'audit':
        print(json.dumps(taskrunner.verify_audit(cfg.state_dir / 'audit.jsonl')))
        return
    runner = _runner(args, cfg)
    if args.command == 'tasks':
        print(json.dumps(runner.export(), indent=1))
    elif args.command == 'sync':
        if not runner.process_lock.acquire():
            sys.exit('another runner is active')
        try:
            runner.sync()
        finally:
            runner.process_lock.release()
    elif args.command == 'run-once':
        print(json.dumps(runner.run_once()))
    else:
        n = 0
        while not args.max_passes or n < args.max_passes:
            print(json.dumps(runner.run_once()), flush=True)
            n += 1
            time.sleep(args.interval)


def _config_path(args):
    return args.config or (Path('ops/runner.local.toml') if Path('ops/runner.local.toml').exists()
                           else Path('ops/runner.toml'))


def _config(args):
    return taskrunner.load_config(_config_path(args), worker_id=args.worker_id)


def _runner(args, cfg=None):
    cfg = cfg or _config(args)
    return taskrunner.Runner(cfg, GitHubCLI(cfg.repo))


if __name__ == '__main__':
    main()
