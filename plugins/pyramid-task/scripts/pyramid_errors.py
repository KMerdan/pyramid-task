"""Shared legacy runtime exception; no facade import or side effects."""


class PyramidError(RuntimeError):
    # Existing imports and serialized exception references use this public path.
    __module__ = "pyramid_core"


def described(exc):
    """The text of an error for a report. An unexpected one rarely explains itself, so name its type."""
    return str(exc) if isinstance(exc, (PyramidError, OSError)) else f"{type(exc).__name__}: {exc}"
