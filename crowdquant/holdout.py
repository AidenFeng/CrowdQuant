"""Final-holdout access control (issue #34, item 2).

A sealed holdout may be evaluated at most once, by one registered experiment,
and only after the opening is recorded. The opening ledger is an append-only,
hash-chained JSON Lines file (crowdquant.chain) committed under
research/registry/. Every opening line records the experiment, the dataset and
configuration hashes, and a hash per holdout event, so that a later opening of
the same or an overlapping event set is refused.

Rules enforced by ``HoldoutLedger.open`` and re-checked by ``HoldoutLedger.check``
(run in CI by ``python -m crowdquant.integrity check``):

1. The experiment exists in the experiment registry and is ``registered`` (its
   protocol and dataset hash frozen). Proposed, completed or rejected
   experiments cannot open a holdout.
2. The quotes hash to the experiment's frozen ``dataset_sha256`` and carry its
   evidence class.
3. An experiment opens at most one holdout.
4. No holdout event was in any earlier opening, by any experiment.
5. The opening is written before any holdout prediction is scored, so a crash
   or an unwanted result still counts as an opening.

``evaluation.evaluate`` refuses ``evaluate_holdout=True`` without a
``HoldoutAccess`` that matches a ledger line for exactly these quotes and this
configuration. In-process checks can be bypassed by editing code; the
enforceable control is the committed ledger, which CI checks, and the rule that
a holdout result is only reportable with its ``opening_sha256``.
"""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import hashlib
import re
from ._compat import utc_now
from .chain import ChainError, append_chained, read_chained
from .evidence import parse_ts, record_hash

LEDGER = Path('research/registry/holdout_openings.jsonl')
_HEX64 = re.compile(r'[0-9a-f]{64}')
_FIELDS = {'kind', 'experiment_id', 'holdout_sha256', 'event_sha256s', 'events', 'dataset_sha256',
           'config_sha256', 'evidence_class', 'opened_by', 'purpose', 'opened_at'}


class HoldoutError(ValueError):
    pass


def event_sha256(event_id):
    """Per-event hash used for overlap checks; the ledger never stores raw event ids."""
    return hashlib.sha256(f'crowdquant.holdout.event/1:{event_id}'.encode()).hexdigest()


@dataclass(frozen=True)
class HoldoutAccess:
    """Proof, checked against the ledger, that this holdout opening was recorded."""
    ledger_path: Path
    experiment_id: str
    holdout_sha256: str
    dataset_sha256: str
    config_sha256: str
    opening_sha256: str

    def verify(self, holdout_sha256, dataset_sha256, config_sha256):
        if (holdout_sha256, dataset_sha256, config_sha256) != (self.holdout_sha256, self.dataset_sha256,
                                                                self.config_sha256):
            raise HoldoutError('holdout access was recorded for different events, data or configuration')
        rows = HoldoutLedger(self.ledger_path).openings()
        if not any(record_hash(r) == self.opening_sha256 and r['experiment_id'] == self.experiment_id
                   for r in rows):
            raise HoldoutError('holdout access does not match any recorded opening')
        return self


class HoldoutLedger:
    def __init__(self, path=LEDGER, experiments=None):
        self.path, self.experiments = Path(path), experiments

    def openings(self):
        try:
            raw, _ = read_chained(self.path)
        except ChainError as exc:
            raise HoldoutError(str(exc)) from None
        rows = []
        for n, d in raw:
            self._validate_line(n, d)
            rows.append(d)
        self._check_rules(rows)
        return rows

    def _validate_line(self, n, d):
        where = f'{self.path}:{n}'
        if set(d) != _FIELDS or d['kind'] != 'holdout_opening':
            raise HoldoutError(f'{where}: not a holdout opening record')
        for k in ('holdout_sha256', 'dataset_sha256', 'config_sha256'):
            if not _HEX64.fullmatch(str(d[k])):
                raise HoldoutError(f'{where}: {k} must be 64 lowercase hex')
        ev = d['event_sha256s']
        if (not isinstance(ev, list) or not ev or ev != sorted(set(ev)) or d['events'] != len(ev)
                or not all(_HEX64.fullmatch(str(e)) for e in ev)):
            raise HoldoutError(f'{where}: event_sha256s must be a sorted, distinct, non-empty hash list')
        if not str(d['opened_by']).strip() or not str(d['purpose']).strip():
            raise HoldoutError(f'{where}: opened_by and purpose are required')
        parse_ts(d['opened_at'], 'opened_at')

    @staticmethod
    def _check_rules(rows):
        seen_exp, seen_events, last = set(), {}, None
        for d in rows:
            if d['experiment_id'] in seen_exp:
                raise HoldoutError(f"{d['experiment_id']} opened a holdout more than once")
            seen_exp.add(d['experiment_id'])
            reused = [e for e in d['event_sha256s'] if e in seen_events]
            if reused:
                raise HoldoutError(f"{d['experiment_id']}: {len(reused)} holdout events were already opened by "
                                   f"{seen_events[reused[0]]}")
            for e in d['event_sha256s']:
                seen_events[e] = d['experiment_id']
            when = parse_ts(d['opened_at'], 'opened_at')
            if last and when < last:
                raise HoldoutError('holdout openings are not in time order')
            last = when

    def check(self):
        """Ledger integrity plus cross-checks against the experiment registry (used by CI)."""
        rows = self.openings()
        if self.experiments is None:
            return rows
        for d in rows:
            hist = self.experiments.log.history(d['experiment_id'])
            reg = [r for r in hist if r.status == 'registered']
            if not reg:
                raise HoldoutError(f"{d['experiment_id']}: holdout opened without a registered experiment")
            if reg[0].dataset_sha256 != d['dataset_sha256'] or reg[0].evidence_class != d['evidence_class']:
                raise HoldoutError(f"{d['experiment_id']}: opening does not match the registered dataset")
            if reg[0].updated_at and parse_ts(reg[0].updated_at) > parse_ts(d['opened_at']):
                raise HoldoutError(f"{d['experiment_id']}: holdout opened before registration")
            closed = [r for r in hist if r.status in ('completed', 'rejected')]
            if closed and closed[0].updated_at and parse_ts(closed[0].updated_at) < parse_ts(d['opened_at']):
                raise HoldoutError(f"{d['experiment_id']}: holdout opened after the experiment was closed")
        return rows

    def open(self, experiment_id, quotes, config, opened_by, purpose, at=None):
        """Record the single opening of ``experiment_id``'s holdout and return the access it grants."""
        from .evaluation import dataset_sha256, holdout_event_ids
        if self.experiments is None:
            raise HoldoutError('an experiment registry is required to open a holdout')
        if not config.evaluate_holdout:
            raise HoldoutError('open a holdout only with a configuration that evaluates it')
        if not str(opened_by).strip() or not str(purpose).strip():
            raise HoldoutError('opened_by and purpose are required')
        config.validate()
        exp = self.experiments.get(experiment_id)
        if exp.status != 'registered':
            raise HoldoutError(f'{experiment_id} is {exp.status}; only a registered experiment may open its '
                               'holdout')
        classes = {q.source for q in quotes}
        data_hash = dataset_sha256(quotes)
        if data_hash != exp.dataset_sha256 or classes != {exp.evidence_class}:
            raise HoldoutError(f'{experiment_id}: quotes do not match the registered dataset and evidence class')
        ids = holdout_event_ids(quotes, config)
        record = self.record(experiment_id, ids, data_hash, config.sha256(), opened_by, purpose, at=at)
        return HoldoutAccess(self.path, experiment_id, record['holdout_sha256'], data_hash, record['config_sha256'],
                             record_hash(record))

    def record(self, experiment_id, event_ids, dataset_sha256, config_sha256, opened_by, purpose, at=None):
        """Append one opening for ``event_ids`` (the sealed holdout) after every rule check; returns the line.

        ``open`` derives the events from quotes; evaluations that are not built from quotes (for example
        model artifacts scored on the holdout) call this directly.
        """
        if self.experiments is None:
            raise HoldoutError('an experiment registry is required to open a holdout')
        exp = self.experiments.get(experiment_id)
        if exp.status != 'registered':
            raise HoldoutError(f'{experiment_id} is {exp.status}; only a registered experiment may open its '
                               'holdout')
        if dataset_sha256 != exp.dataset_sha256:
            raise HoldoutError(f'{experiment_id}: quotes do not match the registered dataset and evidence class')
        ids = list(event_ids)
        if not ids or len(set(ids)) != len(ids):
            raise HoldoutError('holdout event ids must be non-empty and distinct')
        when = at or utc_now()
        if not isinstance(when, datetime):
            raise HoldoutError('at must be a datetime')
        if exp.updated_at and when < parse_ts(exp.updated_at):
            raise HoldoutError('a holdout cannot be opened before the experiment was registered')
        record = {'kind': 'holdout_opening', 'experiment_id': experiment_id, 'holdout_sha256': record_hash(ids),
                  'event_sha256s': sorted({event_sha256(e) for e in ids}), 'events': len(ids),
                  'dataset_sha256': dataset_sha256, 'config_sha256': config_sha256,
                  'evidence_class': exp.evidence_class, 'opened_by': opened_by, 'purpose': purpose,
                  'opened_at': when.isoformat()}
        rows = self.openings()
        self._validate_line('new', record)
        self._check_rules(rows + [record])
        try:
            append_chained(self.path, [record])
        except ChainError as exc:
            raise HoldoutError(str(exc)) from None
        return record

    def find(self, opening_sha256):
        """The ledger line whose record hash is ``opening_sha256``, or None."""
        return next((r for r in self.openings() if record_hash(r) == opening_sha256), None)


def main(argv=None):
    import argparse
    from .governance import ExperimentRegistry
    p = argparse.ArgumentParser(prog='python -m crowdquant.holdout', description='Check the holdout opening ledger')
    p.add_argument('command', choices=['check'])
    p.add_argument('--ledger', type=Path, default=LEDGER)
    p.add_argument('--experiments', type=Path, default=Path('research/registry/experiments.jsonl'))
    args = p.parse_args(argv)
    rows = HoldoutLedger(args.ledger, ExperimentRegistry(args.experiments)).check()
    print(f'holdout ledger OK: {len(rows)} opening(s), each experiment and event at most once')


if __name__ == '__main__':
    main()
