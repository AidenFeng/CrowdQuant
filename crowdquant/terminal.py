"""Offline research terminal: one self-contained HTML page for exploring synthetic results.

    python -m crowdquant.terminal            # writes docs/terminal/index.html
    python -m crowdquant.terminal --check    # fails if the committed page is stale

No server, no network, no external assets. The page embeds data computed here from the
synthetic world and from recorded study results, and renders charts in the browser with
the design tokens (light and dark). Everything shown is synthetic or analytical and is
labelled as such; nothing is market evidence, a forecast of a real event or a trading
recommendation. Output is deterministic for a given repository state.
"""
from datetime import timedelta
from html import escape
from pathlib import Path
import argparse
import json
import sys

from .adapters import SyntheticAdapter
from .charts import THEMES
from .lab import COST_SCENARIOS, snapshot_hash
from .replay import SCENARIOS, ConsumerWaitPolicy, InventoryRoundTripPolicy, correlated_inventory_risk, replay
from .synthetic import synthetic_world

OUT = Path('docs/terminal/index.html')
REGIMES = {-1: 'declining', 0: 'flat', 1: 'rising'}     # engineered by crowdquant/synthetic.py (index mod 3)
CENSOR_HOURS = 4.0
RISK_RHOS = ((0.0, 0.0), (0.1, 0.0), (0.1, 0.2), (0.2, 0.4), (0.3, 0.5))
RISK_EXIT = (0.5, 0.75, 0.9)


def _hours(t, cutoff):
    return round((cutoff - t).total_seconds() / 3600, 3)


def _event_data(n_events=36, seed=42):
    from .cutoffs import CutoffEvidence, CutoffRegistry
    from random import Random
    adapter = SyntheticAdapter(n_events, seed)
    snaps = adapter.collect()
    registry, cuts = synthetic_world(adapter.quotes)
    face = {k: t.face_value for k, t in registry.tiers.items()}
    cost = COST_SCENARIOS[1]
    events = sorted({s.event_id for s in snaps})
    cutoff = {e: cuts.ex_post_cutoff(e).earliest for e in events}
    # A 4-hour censoring interval around every true cutoff (seeded position), as in the PR #40 study.
    rng, censored = Random(14), CutoffRegistry(list(cuts.records.values()))
    for r in sorted(cuts.records.values(), key=lambda r: r.evidence_id):
        f = rng.random()
        true = cutoff[r.event_id]
        lo, hi = true - f * timedelta(hours=CENSOR_HOURS), true + (1 - f) * timedelta(hours=CENSOR_HOURS)
        censored.add(CutoffEvidence(r.evidence_id + '-interval', r.event_id, r.kind, hi.isoformat(), 'terminal',
                                    'synthetic', 'medium', last_open_at=lo.isoformat(),
                                    first_closed_at=hi.isoformat(), tier_id=r.tier_id, supersedes=r.evidence_id))
    out = {e: {'event_id': e, 'name': registry.events[e].name, 'cutoff': cutoff[e].isoformat(),
               'regime': REGIMES[(-1, 0, 1)[int(e.split('-')[-1]) % 3]] if e.split('-')[-1].isdigit() else '',
               'path': [], 'lots': {}, 'settlement': {}, 'consumer': {}} for e in events}
    for s in snaps:
        out[s.event_id]['path'].append([_hours(s.time, cutoff[s.event_id]), s.best_bid, s.best_ask])
    for e in events:
        eff = censored.ex_post_cutoff(e)
        out[e]['interval'] = [_hours(eff.latest, cutoff[e]), _hours(eff.earliest, cutoff[e])]
    for name, sc in SCENARIOS.items():
        inv = replay(snaps, InventoryRoundTripPolicy(face), cuts, cost, sc, registry, budget=1000.0, seed=0,
                     fill_draws='keyed')
        for lot in inv.lots:
            e = lot['event_id']
            from .evidence import parse_ts
            out[e]['lots'].setdefault(name, []).append({
                'opened': _hours(parse_ts(lot['opened_at']), cutoff[e]), 'cost': round(lot['cost'], 2),
                'outcome': lot['outcome'],
                'closed': None if not lot.get('closed_at') else _hours(parse_ts(lot['closed_at']), cutoff[e]),
                'pnl': None if lot['pnl'] is None else round(lot['pnl'], 2)})
        for b in ('earliest', 'latest'):
            r = replay(snaps, InventoryRoundTripPolicy(face), censored, cost, sc, registry, budget=1000.0, seed=0,
                       settlement_bound=b, fill_draws='keyed')
            per = {}
            for lot in r.lots:
                per[lot['event_id']] = round(per.get(lot['event_id'], 0.0) + (lot['pnl'] or 0.0), 2)
            for e in events:
                out[e]['settlement'].setdefault(name, {})[b] = per.get(e)
        con = replay(snaps, ConsumerWaitPolicy(willingness_to_pay=100.0), cuts, cost, sc, registry, budget=10_000.0,
                     wtp=100.0, fill_draws='keyed')
        got = {lot['event_id']: round(lot['cost'], 2) for lot in con.lots}
        for e in events:
            out[e]['consumer'][name] = got.get(e)
    return snaps, registry, cuts, cost, [out[e] for e in events]


def _risk(snaps, cuts, cost):
    first, positions = {}, []
    for s in snaps:
        first.setdefault(s.key, s)
    rows = []
    for p_exit in RISK_EXIT:
        positions = []
        for key, s in first.items():
            eff = cuts.ex_post_cutoff(key[0], tier_id=key[1])
            exit_snap = next((x for x in snaps if x.key == key and x.best_bid is not None
                              and timedelta(0) < eff.earliest - x.time <= timedelta(hours=1)), None)
            if exit_snap is None or s.best_ask is None:
                continue
            positions.append({'cost': s.best_ask + cost.fee('buyer', s.best_ask),
                              'exit_proceeds': max(0.0, exit_snap.best_bid - cost.fee('seller', exit_snap.best_bid)),
                              'p_exit': p_exit, 'group': '%d-W%02d' % eff.earliest.isocalendar()[:2]})
        for rm, rg in RISK_RHOS:
            r = correlated_inventory_risk(positions, rm, rg, n_sims=4000, seed=11)
            rows.append({'p_exit': p_exit, 'rho_market': rm, 'rho_group': rg,
                         **{k: round(r[k], 2) for k in ('mean_pnl', 'sd_pnl', 'var_95', 'cvar_95', 'prob_loss',
                                                        'worst')}, 'positions': r['positions']})
    return rows


def _studies(root):
    reg = root / 'research/registry/experiments.jsonl'
    latest = {}
    if reg.exists():
        for line in reg.read_text().splitlines():
            if line.strip():
                d = json.loads(line)
                latest[d['experiment_id']] = d
    exps = [{'id': k, 'title': d['title'], 'status': d['status'], 'evidence': d['evidence_class'],
             'negative': d.get('negative_result'),
             'note': f'research/experiments/{k}.md'} for k, d in sorted(latest.items())]
    figs = sorted(str(p.relative_to(root)) for p in (root / 'research/figures').glob('*/*.svg')
                  if not p.name.endswith(('.light.svg', '.dark.svg'))) if (root / 'research/figures').exists() else []
    return exps, figs


def build(root=Path('.')):
    snaps, registry, cuts, cost, events = _event_data()
    exps, figs = _studies(root)
    data = {'dataset_sha256': snapshot_hash(snaps), 'cost': cost.label, 'censor_hours': CENSOR_HOURS,
            'scenarios': {k: {'fill': v.take_fill_probability, 'latency': v.latency_minutes}
                          for k, v in SCENARIOS.items()},
            'events': events, 'risk': _risk(snaps, cuts, cost), 'experiments': exps,
            'figures': ['../../' + f for f in figs]}
    return PAGE.replace('/*DATA*/', json.dumps(data, separators=(',', ':'), sort_keys=True)) \
               .replace('/*TOKENS*/', _css())


def _css():
    block = lambda t: ';'.join(f'--{k}:{v}' for k, v in THEMES[t].items())
    return f':root{{{block("light")}}}@media (prefers-color-scheme: dark){{:root{{{block("dark")}}}}}'


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>CrowdQuant research terminal (offline, synthetic)</title>
<style>/*TOKENS*/
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 Inter,ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
header{padding:28px 40px 12px}h1{font-size:24px;font-weight:650;margin:0}h2{font-size:17px;font-weight:650;margin:0 0 4px}
.sub{color:var(--muted)}.banner{margin:14px 40px 0;padding:10px 14px;border:1px solid var(--border);border-radius:12px;background:var(--lane);color:var(--muted)}
nav{display:flex;gap:6px;padding:14px 40px 0}nav button{font:inherit;border:1px solid var(--border);background:var(--card);color:var(--muted);border-radius:999px;padding:6px 14px;cursor:pointer}
nav button[aria-selected=true]{color:var(--text);border-color:var(--line);font-weight:600}
main{padding:18px 40px 40px}.grid{display:grid;grid-template-columns:340px 1fr;gap:18px}.card{background:var(--card);border:1px solid var(--border);border-radius:16px;padding:18px}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--border);font-variant-numeric:tabular-nums}th{color:var(--subtle);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.06em}
td.n,th.n{text-align:right}tr.ev{cursor:pointer}tr.ev:hover td{background:var(--lane)}tr.ev.sel td{background:var(--lane);font-weight:600}
.list{max-height:640px;overflow:auto}.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:12px 0}.kpi{border:1px solid var(--border);border-radius:12px;padding:10px 12px}.kpi b{display:block;font-size:20px}
.kpi span{color:var(--muted);font-size:12px}select{font:inherit;background:var(--card);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:4px 8px}
.muted{color:var(--muted)}.figs img{width:100%;border:1px solid var(--border);border-radius:12px;margin-bottom:16px;background:var(--bg)}
svg text{fill:var(--muted);font-size:12px}.legend{display:flex;gap:18px;color:var(--muted);font-size:12px;margin-top:6px}
[hidden]{display:none!important}
</style></head><body>
<header><h1>CrowdQuant research terminal</h1><div class="sub">Offline explorer of synthetic replay, settlement and risk scenarios · generated by <code>python -m crowdquant.terminal</code></div></header>
<div class="banner" role="note"><b>Synthetic diagnostics only.</b> Generated events and quotes under labeled fee and fill assumptions: not market evidence, not a forecast of a real event and not a trading recommendation. No live data, orders or network access.</div>
<nav role="tablist"><button role="tab" data-tab="events" aria-selected="true">Event explorer</button><button role="tab" data-tab="risk">Risk scenarios</button><button role="tab" data-tab="studies">Studies</button><button role="tab" data-tab="figures">Figures</button></nav>
<main>
<section id="events"><div class="grid"><div class="card"><h2>Events</h2><div class="sub">36 synthetic events · engineered terminal regime</div>
<p><label>Execution <select id="scn"></select></label></p><div class="list"><table><thead><tr><th>Event</th><th>Regime</th><th class="n">Inventory P&amp;L</th></tr></thead><tbody id="evlist"></tbody></table></div></div>
<div class="card"><h2 id="evtitle"></h2><div class="sub" id="evsub"></div><div class="kpis" id="evkpi"></div><div id="chart"></div>
<div class="legend"><span>━ ask</span><span>┅ bid</span><span>▲ simulated entry</span><span>● sale</span><span>✕ expiry</span><span>▒ 4 h censoring interval</span></div>
<h2 style="margin-top:18px">Simulated lots</h2><table><thead><tr><th>Opened (h before cutoff)</th><th class="n">Cost</th><th>Outcome</th><th>Closed</th><th class="n">P&amp;L</th></tr></thead><tbody id="lots"></tbody></table>
<h2 style="margin-top:18px">Settlement sensitivity</h2><div class="sub">Event P&amp;L when the 4 h interval is settled at its earliest or latest bound (keyed fill draws, EXP-0003). Scenario values, not bounds.</div><table><thead><tr><th>Execution</th><th class="n">Earliest</th><th class="n">Latest</th><th class="n">Difference</th></tr></thead><tbody id="settle"></tbody></table></div></div></section>
<section id="risk" hidden><div class="card"><h2>Correlated inventory book</h2><div class="sub">One position per event at the first ask, exit one hour before the cutoff with an assumed probability; Gaussian copula with market and weekly group factors (4,000 simulations). Assumptions, not estimates.</div>
<p><label>Exit probability <select id="pexit"></select></label></p><div class="kpis" id="riskkpi"></div><div id="riskchart"></div>
<table><thead><tr><th>ρ market</th><th>ρ group</th><th class="n">Mean P&amp;L</th><th class="n">SD</th><th class="n">VaR 95</th><th class="n">CVaR 95</th><th class="n">P(loss)</th></tr></thead><tbody id="risktab"></tbody></table></div></section>
<section id="studies" hidden><div class="card"><h2>Registered experiments</h2><div class="sub">From research/registry/experiments.jsonl · notes in research/experiments/</div><table><thead><tr><th>ID</th><th>Title</th><th>Status</th><th>Evidence</th><th>Negative result</th></tr></thead><tbody id="exps"></tbody></table></div></section>
<section id="figures" hidden><div class="figs" id="figs"></div></section>
</main>
<script>
const D=/*DATA*/;
const $=id=>document.getElementById(id), fmt=v=>v==null?'—':(v<0?'−':'')+'$'+Math.abs(v).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
const tab=t=>{document.querySelectorAll('nav button').forEach(x=>x.setAttribute('aria-selected',x.dataset.tab===t));
 document.querySelectorAll('main section').forEach(s=>s.hidden=s.id!==t)};
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{tab(b.dataset.tab);history.replaceState(null,'','#view-'+b.dataset.tab)});
{const h=location.hash.replace('#view-','');if(['events','risk','studies','figures'].includes(h))tab(h)}
const scn=$('scn');Object.keys(D.scenarios).forEach(k=>scn.add(new Option(`${k} (fill ${D.scenarios[k].fill}, ${D.scenarios[k].latency} min)`,k)));scn.value='central';
let cur=D.events[0].event_id;
const pnl=(e,s)=>(e.lots[s]||[]).reduce((a,l)=>a+(l.pnl||0),0);
function list(){const s=scn.value;$('evlist').innerHTML=D.events.map(e=>`<tr class="ev${e.event_id===cur?' sel':''}" data-id="${e.event_id}"><td>${e.event_id}</td><td>${e.regime}</td><td class="n">${(e.lots[s]||[]).length?fmt(pnl(e,s)):'no trade'}</td></tr>`).join('');
 document.querySelectorAll('tr.ev').forEach(r=>r.onclick=()=>{cur=r.dataset.id;list();show()})}
function chart(e,s){const W=760,H=300,L=52,R=16,T=12,B=34,xs=e.path.map(p=>p[0]),vals=e.path.flatMap(p=>[p[1],p[2]]).filter(v=>v!=null);
 const x0=Math.max(...xs,e.interval[1]),x1=Math.min(0,e.interval[0]),y0=Math.min(...vals)*0.95,y1=Math.max(...vals)*1.05;
 const X=h=>L+(x0-h)/(x0-x1)*(W-L-R),Y=v=>T+(y1-v)/(y1-y0)*(H-T-B);
 const line=(i,dash,c)=>`<path d="${e.path.filter(p=>p[i]!=null).map((p,j)=>(j?'L':'M')+X(p[0]).toFixed(1)+' '+Y(p[i]).toFixed(1)).join(' ')}" fill="none" stroke="var(--${c})" stroke-width="2" ${dash?'stroke-dasharray="5 5"':''}/>`;
 let g=`<rect x="${X(e.interval[1])}" y="${T}" width="${X(e.interval[0])-X(e.interval[1])}" height="${H-T-B}" fill="var(--text)" fill-opacity=".07"/>`;
 for(let k=0;k<=4;k++){const v=y0+(y1-y0)*k/4;g+=`<path d="M${L} ${Y(v)} H${W-R}" stroke="var(--border)"/><text x="${L-6}" y="${Y(v)+4}" text-anchor="end">$${v.toFixed(0)}</text>`}
 for(let h=Math.ceil(x1);h<=Math.floor(x0);h+=2)g+=`<text x="${X(h)}" y="${H-12}" text-anchor="middle">${h<0?"+"+(-h)+"h after":h+"h"}</text>`;
 g+=`<path d="M${X(0)} ${T} V${H-B}" stroke="var(--line)" stroke-dasharray="2 4"/><text x="${X(0)-4}" y="${T+12}" text-anchor="end">cutoff</text>`;
 g+=line(2,false,'text')+line(1,true,'muted');
 (e.lots[s]||[]).forEach(l=>{const p=e.path.reduce((a,b)=>Math.abs(b[0]-l.opened)<Math.abs(a[0]-l.opened)?b:a);
  g+=`<path d="M${X(l.opened)} ${Y(p[2])-8} l6 10 h-12z" fill="var(--text)"><title>entry ${fmt(l.cost)}</title></path>`;
  if(l.closed!=null){const q=e.path.reduce((a,b)=>Math.abs(b[0]-l.closed)<Math.abs(a[0]-l.closed)?b:a),y=Y(q[1]||q[2]);
   g+=l.outcome==='sold'?`<circle cx="${X(l.closed)}" cy="${y}" r="5" fill="var(--icon)"><title>sale, P&amp;L ${fmt(l.pnl)}</title></circle>`:`<text x="${X(l.closed)}" y="${y+5}" text-anchor="middle" style="fill:var(--text);font-size:15px">✕</text>`}});
 return `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:900px" role="img" aria-label="Synthetic bid and ask path for ${e.event_id}">${g}<text x="${(L+W)/2}" y="${H}" text-anchor="middle">hours before the true cutoff</text></svg>`}
function show(){const e=D.events.find(x=>x.event_id===cur),s=scn.value,lots=e.lots[s]||[];
 $('evtitle').textContent=`${e.event_id} · ${e.regime} regime`;$('evsub').textContent=`${e.name} · true cutoff ${e.cutoff.replace('T',' ').slice(0,16)} UTC · ${D.cost}`;
 $('evkpi').innerHTML=[['Inventory P&L',lots.length?fmt(pnl(e,s)):'no trade'],['Lots',lots.length],['Consumer all-in',e.consumer[s]==null?'not acquired':fmt(e.consumer[s])],['Settlement Δ',fmt(e.settlement[s].earliest==null||e.settlement[s].latest==null?null:e.settlement[s].earliest-e.settlement[s].latest)]].map(([a,b])=>`<div class="kpi"><span>${a}</span><b>${b}</b></div>`).join('');
 $('chart').innerHTML=chart(e,s);
 $('lots').innerHTML=lots.length?lots.map(l=>`<tr><td>${l.opened.toFixed(2)}</td><td class="n">${fmt(l.cost)}</td><td>${l.outcome}</td><td>${l.closed==null?'—':l.closed.toFixed(2)+' h'}</td><td class="n">${fmt(l.pnl)}</td></tr>`).join(''):'<tr><td colspan="5" class="muted">No simulated position in this scenario.</td></tr>';
 $('settle').innerHTML=Object.keys(D.scenarios).map(k=>{const a=e.settlement[k].earliest,b=e.settlement[k].latest;return `<tr><td>${k}</td><td class="n">${fmt(a)}</td><td class="n">${fmt(b)}</td><td class="n">${a==null||b==null?'—':fmt(a-b)}</td></tr>`}).join('')}
scn.onchange=()=>{list();show()};list();show();
const pe=$('pexit');[...new Set(D.risk.map(r=>r.p_exit))].forEach(p=>pe.add(new Option(p,p)));pe.value='0.75';
function risk(){const rows=D.risk.filter(r=>String(r.p_exit)===pe.value),base=rows[0];
 $('riskkpi').innerHTML=[['Positions',base.positions],['Mean P&L',fmt(base.mean_pnl)],['CVaR 95, independent',fmt(base.cvar_95)],['CVaR 95, ρ=(0.3, 0.5)',fmt(rows[rows.length-1].cvar_95)]].map(([a,b])=>`<div class="kpi"><span>${a}</span><b>${b}</b></div>`).join('');
 const W=760,H=220,L=60,mx=Math.max(...rows.map(r=>r.cvar_95))*1.1,bw=(W-L)/rows.length;
 $('riskchart').innerHTML=`<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px" role="img" aria-label="CVaR by correlation">${rows.map((r,i)=>{const h=(H-40)*r.cvar_95/mx;return `<rect x="${L+i*bw+bw*.2}" y="${H-24-h}" width="${bw*.6}" height="${h}" rx="3" fill="var(--muted)"/><text x="${L+i*bw+bw/2}" y="${H-28-h}" text-anchor="middle" style="fill:var(--text)">${fmt(r.cvar_95)}</text><text x="${L+i*bw+bw/2}" y="${H-6}" text-anchor="middle">ρ ${r.rho_market}/${r.rho_group}</text>`}).join('')}<text x="4" y="14">CVaR 95 (loss)</text></svg>`;
 $('risktab').innerHTML=rows.map(r=>`<tr><td>${r.rho_market}</td><td>${r.rho_group}</td><td class="n">${fmt(r.mean_pnl)}</td><td class="n">${fmt(r.sd_pnl)}</td><td class="n">${fmt(r.var_95)}</td><td class="n">${fmt(r.cvar_95)}</td><td class="n">${(r.prob_loss*100).toFixed(1)}%</td></tr>`).join('')}
pe.onchange=risk;risk();
$('exps').innerHTML=D.experiments.map(x=>`<tr><td>${x.id}</td><td>${x.title}</td><td>${x.status}</td><td>${x.evidence}</td><td>${x.negative==null?'—':x.negative?'yes':'no'}</td></tr>`).join('');
$('figs').innerHTML=D.figures.length?D.figures.map(f=>`<img src="${f}" alt="Research figure ${f.split('/').pop()}" loading="lazy">`).join(''):'<p class="muted">No research figures recorded yet.</p>';
</script></body></html>
"""


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--out', type=Path, default=OUT)
    p.add_argument('--check', action='store_true', help='Fail if the committed page differs from a fresh build')
    a = p.parse_args(argv)
    page = build()
    if a.check:
        if not a.out.exists() or a.out.read_text() != page:
            print(f'STALE {a.out}; run python -m crowdquant.terminal', file=sys.stderr)
            return 1
        print(f'{a.out} is current')
        return 0
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(page)
    print(f'wrote {a.out} ({len(page) // 1024} KiB)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
