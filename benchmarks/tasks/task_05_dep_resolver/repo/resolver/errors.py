"""Error hierarchy for package dependency resolution."""


class ResolutionError(Exception):
    """Base error for all resolver failures."""


class InvalidVersionError(ResolutionError, ValueError):
    """Raised when a version string cannot be parsed."""


class InvalidConstraintError(ResolutionError, ValueError):
    """Raised when a version constraint string cannot be parsed."""


class PackageNotFoundError(ResolutionError, LookupError):
    """Raised when a required package does not exist in the registry."""


class CycleError(ResolutionError):
    """Raised when a directed dependency cycle is detected."""


class ConflictError(ResolutionError):
    """Raised when no version assignment satisfies all dependency constraints."""
