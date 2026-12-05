"""Shared finite-float coercion helpers.

Several scientific helpers historically used the pattern
``float(x) if math.isfinite(float(x or 0.0)) else default``.  When ``x`` was
``None`` the guard evaluated ``float(0.0)`` (finite) and then the value branch
called ``float(None)``, raising ``TypeError``.  Use this helper instead so that
missing, non-numeric and non-finite inputs all take the documented default.
"""

import math
from typing import Any


def finite_float(value: Any, default: float) -> float:
    """Return ``float(value)`` when finite, otherwise ``float(default)``."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return float(default)
    return number if math.isfinite(number) else float(default)


__all__ = ["finite_float"]
