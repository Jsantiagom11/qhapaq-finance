"""Shared base for enums with value-like string formatting."""

from enum import StrEnum


class StringEnum(StrEnum):
    """Preserve the Qhapaq base class for string-valued enums."""
