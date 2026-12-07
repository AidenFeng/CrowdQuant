"""Shared evidence vocabulary, timestamps and hashing.

Every record that enters CrowdQuant carries an evidence class. The class
determines what kind of claim the record can support; see
docs/architecture.md, "Evidence classes".
"""
from datetime import datetime
import hashlib
import json
import math

# Ordered from weakest to strongest claim about real market behavior.
EVIDENCE_CLASSES = {
    'synthetic': 'Fictional data generated for software and method testing. Never evidence.',
    'platform_documentation': 'Public platform text (help center, terms). States rules, not behavior.',
    'manual_observation': "Researcher's firsthand observation in a normal browser or at a venue. Unverified.",
    'own_transaction_record': "Researcher's own receipt or confirmation. Verified for that transaction only.",
    'authorized_import': 'Historical data obtained under a recorded permission grant.',
    'authorized_live': 'Live data obtained under a recorded permission grant. No implementation exists.',
}

# Classes that may support an empirical finding (subject to sample and validation).
EMPIRICAL_CLASSES = frozenset({'own_transaction_record', 'authorized_import', 'authorized_live'})

CONFIDENCE_LEVELS = ('low', 'medium', 'high')


def parse_ts(value, field='timestamp'):
    """Parse an ISO 8601 timestamp and require an explicit UTC offset."""
    if isinstance(value, datetime):
        dt = value
    else:
        if not isinstance(value, str) or not value:
            raise ValueError(f'{field}: timestamp required')
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.utcoffset() is None:
        raise ValueError(f'{field}: explicit timezone offset required')
    return dt


def optional_ts(value, field='timestamp'):
    return None if value in (None, '') else parse_ts(value, field)


def check_evidence_class(value):
    if value not in EVIDENCE_CLASSES:
        raise ValueError(f'Unknown evidence class: {value!r}')
    return value


def check_confidence(value):
    if value not in CONFIDENCE_LEVELS:
        raise ValueError(f'Confidence must be one of {CONFIDENCE_LEVELS}')
    return value


def check_price(value, field, allow_none=False):
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f'{field}: positive finite number required')
    return float(value)


def check_nonnegative(value, field, allow_none=False):
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f'{field}: nonnegative finite number required')
    return float(value)


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), default=str)


def sha256_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def record_hash(obj):
    """Stable content hash of a JSON-serializable record."""
    return sha256_text(canonical_json(obj))
