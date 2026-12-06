"""Generate a standalone, local, read-only HTML research dashboard."""
import argparse
import html
import json
from pathlib import Path


def render(result):
    esc = lambda x: html.escape(str(x))
    research = result['research']
    consumer = result['consumer']
    inv = result['inventory']
    folds = ''.join(f'<tr><td>{i+1}</td><td>{f["train_events"]}</td><td>{f["test_events"]}</td><td>{f["n"]}</td><td>${f["baseline_mae"]:.2f}</td><td>${f["ridge_mae"]:.2f}</td></tr>' for i,f in enumerate(research['folds']))
    def cost(v): return 'N/A' if v is None else f'${v:.2f}'
    policies = ''.join(f'<tr><td>{esc(k)}</td><td>{v["quote_availability_rate"]:.1%}</td><td>{cost(v["mean_cost_if_available"])}</td></tr>' for k,v in consumer['policies'].items())
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>CrowdQuant Research</title><style>
    *{{box-sizing:border-box}}body{{font:15px system-ui,sans-serif;color:#182b3b;background:#f4f6f8;margin:0}}main{{max-width:1000px;margin:auto;padding:32px 20px}}h1{{font-size:32px;margin:0}}h2{{font-size:19px;margin-top:0}}.sub{{color:#53697b}}.notice{{border-left:4px solid #9b661e;background:#fff5e4;padding:14px;margin:24px 0}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}}section,.metric{{background:white;padding:20px;border:1px solid #dce3e8;border-radius:10px;margin-bottom:16px}}.metric strong{{font-size:27px;display:block;margin:8px 0}}table{{border-collapse:collapse;width:100%}}td,th{{text-align:left;padding:10px;border-bottom:1px solid #e6ebee}}th{{color:#506575;font-size:12px}}.scroll{{overflow-x:auto}}small{{overflow-wrap:anywhere}}
    </style></head><body><main><h1>CrowdQuant Research</h1><p class="sub">Offline research terminal · v{esc(result['version'])} · {esc(result['generated_at'])}</p><div class="notice"><b>{esc(result['source']).upper()} DATA</b> — No verified fills or live trading. Synthetic results are not empirical market evidence.</div>
    <div class="grid"><div class="metric">Quote records<strong>{result['quote_count']:,}</strong></div><div class="metric">Persistence MAE<strong>${research['mae']['persistence']:.2f}</strong></div><div class="metric">Ridge MAE<strong>${research['mae']['ridge']:.2f}</strong></div></div>
    <section><h2>Walk-forward forecast evaluation</h2><p>{esc(research['target'])} · {research['horizon_minutes']} minutes</p><div class="scroll"><table><thead><tr><th>Fold</th><th>Train events</th><th>Test events</th><th>Labels</th><th>Baseline MAE</th><th>Ridge MAE</th></tr></thead><tbody>{folds}</tbody></table></div><p>{esc(research['promotion'])}</p></section>
    <section><h2>Consumer quote replay</h2><p>{esc(consumer['assumption'])}</p><table><thead><tr><th>Policy</th><th>Quote availability</th><th>Mean conditional cost</th></tr></thead><tbody>{policies}</tbody></table></section>
    <section><h2>Inventory stress scenario</h2><p>{esc(inv['assumption'])}</p><div class="grid"><div>Assumed resale probability <b>{inv['exit_probability_assumption']:.0%}</b></div><div>Scenario sum <b>${inv['scenario_total_pnl']:.2f}</b></div><div>Full expiry loss <b>${inv['total_expiry_loss']:.2f}</b></div></div></section><small>Input SHA-256: {esc(result['input_sha256'])}</small></main></body></html>'''


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--output',type=Path,default=Path('artifacts/dashboard.html'))
    args=p.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(render(json.loads(args.input.read_text())),encoding='utf-8')
    print(f'Wrote offline dashboard: {args.output}')

if __name__=='__main__': main()
