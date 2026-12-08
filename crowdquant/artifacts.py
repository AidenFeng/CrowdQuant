"""Content-addressed evaluation artifacts that bind promotion evidence to its sources (issue #24).

An evaluation artifact is a canonical JSON file holding the per-event errors of
the champion and every challenger on the registered holdout, the event clusters,
and a header naming the experiment, its frozen protocol hash, the dataset hash
and each model's artifact hash. Its SHA-256 is recorded when the experiment is
completed. The model registry later reloads the file, checks every binding and
recomputes the comparison itself; a caller can no longer supply a comparison.
"""
from pathlib import Path
import hashlib
import json
from .evidence import canonical_json

KIND = 'crowdquant.evaluation_artifact'
VERSION = 1


class ArtifactError(ValueError):
    pass


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build(experiment, champion, challengers, event_errors, clusters=None, notes='', holdout_opening_sha256=None):
    """Assemble an artifact body.

    experiment: a registered ExperimentRecord. champion: (model_id, artifact_sha256 or None for a
    named baseline such as 'baseline:persistence'). challengers: {model_id: artifact_sha256}.
    event_errors: {model_id: {event_id: [absolute errors]}} for the champion and every challenger.
    holdout_opening_sha256: the record hash of the holdout ledger line (crowdquant.holdout) under which these
    events were opened. Promotion requires it, and the scored events must be exactly the opened events.
    """
    ids = [champion[0], *challengers]
    if set(event_errors) != set(ids):
        raise ArtifactError('event_errors must cover the champion and every challenger, nothing else')
    events = set(event_errors[champion[0]])
    for m in ids:
        if set(event_errors[m]) != events:
            raise ArtifactError(f'{m} is not scored on the same events as the champion')
    if clusters is not None and set(clusters) != events:
        raise ArtifactError('clusters must map exactly the scored events')
    return {'kind': KIND, 'version': VERSION, 'experiment_id': experiment.experiment_id,
            'protocol_sha256': experiment.protocol_sha256, 'dataset_sha256': experiment.dataset_sha256,
            'evidence_class': experiment.evidence_class,
            'champion': {'model_id': champion[0], 'artifact_sha256': champion[1]},
            'challengers': dict(challengers), 'clusters': clusters, 'event_errors': event_errors, 'notes': notes,
            'holdout_opening_sha256': holdout_opening_sha256}


def write(path, body):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (canonical_json(body) + '\n').encode()
    if path.exists() and path.read_bytes() != data:
        raise ArtifactError(f'{path} exists with different content; artifacts are immutable')
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def load(path, expected_sha256):
    path = Path(path)
    if not path.exists():
        raise ArtifactError(f'artifact {path} is missing')
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ArtifactError(f'artifact {path} does not match its registered hash')
    body = json.loads(data)
    if body.get('kind') != KIND or body.get('version') != VERSION:
        raise ArtifactError(f'{path} is not a version {VERSION} evaluation artifact')
    return body
