"""Provider-agnostic market data adapter interface and data permissions.

Every adapter yields validated BookSnapshot records of exactly one evidence
class and reports its provenance. Downstream code (store, features, replay)
depends only on this interface, so sources are interchangeable.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from .._compat import utc_now
from ..evidence import parse_ts, optional_ts

PERMISSION_SCOPES = ('historical_import', 'live_read')


class PermissionError_(PermissionError):
    """Raised when an adapter lacks a valid recorded data permission."""


@dataclass(frozen=True)
class DataPermission:
    """A recorded grant of data access. The grant document itself stays outside Git.

    evidence_ref points to where the written permission is stored (for example a
    local file path or a ticket id); reviewed_by records the human who checked it.
    """
    permission_id: str
    provider: str
    scope: str
    granted_by: str
    granted_at: str
    evidence_ref: str
    reviewed_by: str
    permitted_uses: tuple = ('research',)
    expires_at: str | None = None

    def validate(self):
        for name in ('permission_id', 'provider', 'granted_by', 'evidence_ref', 'reviewed_by'):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f'DataPermission.{name} is required')
        if self.reviewed_by.strip().casefold() == self.granted_by.strip().casefold():
            raise ValueError('DataPermission.reviewed_by must differ from granted_by')
        if 'research' not in self.permitted_uses:
            raise ValueError("DataPermission.permitted_uses must include 'research'")
        if self.scope not in PERMISSION_SCOPES:
            raise ValueError(f'scope must be one of {PERMISSION_SCOPES}')
        start, end = parse_ts(self.granted_at, 'granted_at'), optional_ts(self.expires_at, 'expires_at')
        if end and end <= start:
            raise ValueError('expires_at must follow granted_at')
        return self

    def active(self, scope, at=None):
        at = at or utc_now()
        end = optional_ts(self.expires_at)
        return self.scope == scope and parse_ts(self.granted_at) <= at and (end is None or at < end)


def require_permission(permission, scope, provider):
    """Check a recorded grant. ``provider`` is required: a grant never covers an unnamed source."""
    if permission is None:
        raise PermissionError_(f'{scope} requires a recorded DataPermission (docs/market_feasibility.md)')
    if not isinstance(provider, str) or not provider.strip():
        raise PermissionError_('Name the data provider the permission must cover')
    try:
        permission.validate()
    except ValueError as exc:
        raise PermissionError_(f'Invalid DataPermission: {exc}') from None
    if not permission.active(scope):
        raise PermissionError_(f'DataPermission {permission.permission_id} is not active for {scope}')
    if permission.provider != provider:
        raise PermissionError_(f'DataPermission covers {permission.provider}, not {provider}')
    return permission


@dataclass(frozen=True)
class Provenance:
    adapter: str
    evidence_class: str
    description: str
    permission_id: str | None = None
    input_sha256: str | None = None


class MarketDataAdapter(ABC):
    """Common interface. Implementations must not perform network access unless
    they are an authorized live adapter that has passed separate review."""
    name = 'abstract'
    evidence_class = None

    @abstractmethod
    def snapshots(self):
        """Yield validated BookSnapshot objects in nondecreasing available_at order."""

    @abstractmethod
    def provenance(self) -> Provenance:
        ...

    def collect(self):
        out = list(self.snapshots())
        for s in out:
            s.validate()
            if s.evidence_class != self.evidence_class:
                raise ValueError(f'{self.name} yielded {s.evidence_class} records')
        return sorted(out, key=lambda s: (s.time, s.key))
