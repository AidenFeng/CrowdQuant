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
    h = sub.add_parser('spec-hash', help='Print the hash to authorize for an issue body file')
    h.add_argument('body', type=Path)
    pay = sub.add_parser('authorization-payload', help='Print the payload to SSH-sign for /authorize')
    pay.add_argument('issue', type=int)
    pay.add_argument('spec_sha256')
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
    if args.command == 'spec-hash':
        print(taskrunner.spec_sha256(taskrunner.parse_spec(args.body.read_text(encoding='utf-8'))))
        return
    cfg = _config(args)
    if args.command == 'authorization-payload':
        from crowdquant.signing import payload_bytes
        sys.stdout.buffer.write(payload_bytes(taskrunner.authorization_payload(cfg.repo, args.issue,
                                                                               args.spec_sha256)))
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


def _config(args):
    path = args.config or (Path('ops/runner.local.toml') if Path('ops/runner.local.toml').exists()
                           else Path('ops/runner.toml'))
    return taskrunner.load_config(path, worker_id=args.worker_id)


def _runner(args, cfg=None):
    cfg = cfg or _config(args)
    return taskrunner.Runner(cfg, GitHubCLI(cfg.repo))


if __name__ == '__main__':
    main()
