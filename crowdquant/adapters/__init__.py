"""Interchangeable market data adapters (see docs/architecture.md)."""
from .base import DataPermission, MarketDataAdapter, PermissionError_, Provenance, require_permission
from .sources import AuthorizedLiveAdapter, HistoricalImportAdapter, ManualObservationAdapter, SyntheticAdapter

__all__ = ['DataPermission', 'MarketDataAdapter', 'PermissionError_', 'Provenance', 'require_permission',
           'AuthorizedLiveAdapter', 'HistoricalImportAdapter', 'ManualObservationAdapter', 'SyntheticAdapter']
