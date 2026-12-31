"""Small validators for taxonomy YAML: each returns the value checked, or raises with ``where`` in the message."""

from __future__ import annotations

from enum import Enum
from typing import Any, TypeVar

_E = TypeVar('_E', bound=Enum)
_T = TypeVar('_T')


def require_type(value: object, expected: type[_T], where: str) -> _T:
    if not isinstance(value, expected):
        raise TypeError(f'{where} must be {expected.__name__}, got {type(value).__name__}')
    return value


def require_mapping(value: object, where: str) -> dict[str, Any]:
    return require_type(value, dict, where)


def require_dict(value: object, key_type: type, value_type: type, where: str) -> dict:
    """A non-empty dict whose keys and values have the given types."""
    value = require_type(value, dict, where)
    if not value:
        raise ValueError(f'{where} must not be empty')
    for key, item in value.items():
        require_type(key, key_type, f'{where} key {key!r}')
        require_type(item, value_type, f'{where}.{key}')
    return value


def require_nonempty(value: object, where: str) -> str:
    value = require_type(value, str, where)
    if not value.strip():
        raise ValueError(f'{where} must not be empty')
    return value


def require_enum(value: object, enum: type[_E], where: str) -> _E:
    try:
        return enum(value)
    except ValueError:
        raise ValueError(f'{where} has invalid value: {value!r} (expected one of {[e.value for e in enum]})') from None


def require_probability(value: object, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f'{where} must be a number, got {type(value).__name__}')
    if not 0 <= value <= 1:
        raise ValueError(f'{where} must be between 0 and 1, got {value}')
    return float(value)
