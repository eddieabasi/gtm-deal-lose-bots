"""Errors raised by the agents. Messages stay free of secrets."""


class GTMError(Exception):
    """Base error for this package."""


class ConfigurationError(GTMError):
    """The process is missing a setting it needs for the requested path."""


class CRMError(GTMError):
    """A CRM adapter failed while reading or writing."""


class CRMWriteDisabled(CRMError):
    """A write was attempted while CRM write-back is off."""


class ExtractionError(GTMError):
    """The model returned a loss-reason payload this package could not use."""
