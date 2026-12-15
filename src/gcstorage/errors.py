"""Exceptions raised at the data boundaries."""


class GcStorageError(Exception):
    """Base class for every error this package raises on purpose."""


class NoValidCurveError(GcStorageError):
    """The REE visiona service answered ``curva ... no valida`` for the requested day."""


class SchemaError(GcStorageError):
    """A response body does not match the expected structure or types."""


class HttpFetchError(GcStorageError):
    """A request failed after all retries, or with a status that is not retried."""


class CacheCorruptError(GcStorageError):
    """A cached file does not match its recorded SHA-256 checksum."""


class MissingCacheError(GcStorageError):
    """Data needed for an analysis is not in the local cache."""


class MissingCredentialError(GcStorageError):
    """A credential required by a data source is not set in the environment."""


class CoverageError(GcStorageError):
    """A series does not cover the requested time index."""
