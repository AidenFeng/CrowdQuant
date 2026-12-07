"""Local CLI; no network access or order submission."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
from .market import load_csv, save_csv
from .synthetic import generate
from .research import evaluate
from .backtest import consumer_replay, inventory_stress


def main():
    parser = argparse.ArgumentParser(description='CrowdQuant offline research')
    sub = parser.add_subparsers(dest='command', required=True)
    demo = sub.add_parser('demo', help='Create synthetic fixture')
    demo.add_argument('--output', type=Path, default=Path('data/synthetic.csv'))
    demo.add_argument('--events', type=int, default=36)
    run = sub.add_parser('research', help='Validate data and write a reproducible report')
    run.add_argument('--input', type=Path, required=True)
    run.add_argument('--output', type=Path, default=Path('artifacts/research_run.json'))
    run.add_argument('--budget', type=float, default=150.)
    rep = sub.add_parser('replay', help='Synthetic event-time replay study (EXP-0002)')
    rep.add_argument('--events', type=int, default=36)
    rep.add_argument('--output', type=Path, default=Path('artifacts/replay_run.json'))
    ev = sub.add_parser('evaluate', help='Point-in-time forecasting evaluation (issue #20)')
    ev.add_argument('--input', type=Path, required=True)
    ev.add_argument('--output', type=Path, default=Path('artifacts/evaluation_run.json'))
    ev.add_argument('--horizon', type=int, default=60)
    ev.add_argument('--embargo', type=int, default=0)
    ev.add_argument('--folds', type=int, default=3)
    ev.add_argument('--holdout-events', type=int, default=0)
    args = parser.parse_args()
    if args.command == 'evaluate':
        from .evaluation import EvaluationConfig, evaluate as evaluate_v1
        cfg = EvaluationConfig(horizon_minutes=args.horizon, embargo_minutes=args.embargo, n_folds=args.folds,
                               holdout_events=args.holdout_events)
        result = evaluate_v1(load_csv(args.input), config=cfg)
        result['input_sha256'] = hashlib.sha256(args.input.read_bytes()).hexdigest()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')
        print(f"{result['evidence_class']} | {result['examples']} labels | config {result['config_sha256'][:12]} | "
              f"{args.output}")
        print(json.dumps(result['mae'], indent=2))
        return
    if args.command == 'replay':
        from .lab import run
        result = run(args.events)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
        print(f"synthetic | {result['snapshots']} snapshots | dataset {result['dataset_sha256'][:12]} | {args.output}")
        print(result['disclaimer'])
        return
    if args.command == 'demo':
        if args.events < 6:
            parser.error('At least six events are required')
        save_csv(args.output, generate(args.events))
        print(f'Wrote fictional market quotes to {args.output}')
        return
    quotes = load_csv(args.input)
    result = {'version':'0.1.0','generated_at':datetime.now(timezone.utc).isoformat(),
              'source':quotes[0].source,'input_sha256':hashlib.sha256(args.input.read_bytes()).hexdigest(),
              'quote_count':len(quotes),'research':evaluate(quotes),'consumer':consumer_replay(quotes,args.budget),
              'inventory':inventory_stress(quotes,args.budget)}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2)+'\n',encoding='utf-8')
    print(f"{result['source']} | {result['quote_count']} quotes | {args.output}")
    print(json.dumps(result['research']['mae'],indent=2))
    print(result['research']['promotion'])

if __name__ == '__main__':
    main()
