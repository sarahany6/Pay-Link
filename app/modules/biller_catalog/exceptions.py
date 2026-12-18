"""Errors raised by the Biller Catalog's admin writes.

The admin routes translate these into HTTP responses; the functions only
raise them.
"""


class CatalogError(Exception):
    """Base class of every error raised by this module."""


class BillerNotFound(CatalogError):
    """No biller exists with the given id."""


class ServiceNotFound(CatalogError):
    """No biller service exists with the given id."""


class InvalidCatalogData(CatalogError, ValueError):
    """A name, amount, required field or fee rule the catalog must not store."""


class DuplicateCatalogName(CatalogError):
    """The biller name, integration key or the biller's service name is already used."""
