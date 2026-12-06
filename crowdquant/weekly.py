"""Local recurring research entrypoint; no scheduler or automatic deployment."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import json
import subprocess
import sys


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--output-root',type=Path,default=Path('artifacts/weekly'))
    args=p.parse_args()
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder=args.output_root/stamp
    folder.mkdir(parents=True,exist_ok=False)
    raw=folder/'run.json'
    subprocess.run([sys.executable,'-m','crowdquant','research','--input',str(args.input),'--output',str(raw)],check=True)
    r=json.loads(raw.read_text())
    try:
        revision=subprocess.check_output(['git','rev-parse','HEAD'],stderr=subprocess.DEVNULL,text=True).strip()
    except (OSError,subprocess.CalledProcessError):
        revision='Unavailable'
    m=r['research']['mae']
    report=f'''# Weekly research run — {stamp}

Source: {r['source']} | Quotes: {r['quote_count']} | Git revision: {revision}

Input SHA-256: `{r['input_sha256']}`

## Forecast comparison

Target: {r['research']['target']}. Persistence MAE: ${m['persistence']:.2f}. Ridge MAE: ${m['ridge']:.2f}.

## Interpretation and limitations

This is a rerun of a fixed research protocol, not a new independent holdout or a model-promotion decision. Synthetic evidence is not market evidence. No verified fills, calibrated probabilities or unconditional liquidity estimates. Inventory results are scenario assumptions only. Review the JSON for fold and policy details. Git revision does not capture uncommitted changes; run from a clean checkout for reproducibility.

## Decision

{r['research']['promotion']}. Human review required. No automatic change to production or live orders.
'''
    (folder/'report.md').write_text(report,encoding='utf-8')
    print(f'Weekly report: {folder / "report.md"}')

if __name__=='__main__': main()
