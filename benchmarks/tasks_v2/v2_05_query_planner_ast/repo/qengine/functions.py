"""Built-in scalar functions for query evaluation."""

from __future__ import annotations

from typing import Any, Callable

from qengine.errors import ExecError


def _fn_upper(args: list[Any]) -> Any:
    if len(args) != 1:
        raise ExecError("UPPER expects exactly 1 argument")
    return None if args[0] is None else str(args[0]).upper()


def _fn_lower(args: list[Any]) -> Any:
    if len(args) != 1:
        raise ExecError("LOWER expects exactly 1 argument")
    return None if args[0] is None else str(args[0]).lower()


def _fn_len(args: list[Any]) -> Any:
    if len(args) != 1:
        raise ExecError("LEN expects exactly 1 argument")
    return None if args[0] is None else len(str(args[0]))


def _fn_coalesce(args: list[Any]) -> Any:
    if not args:
        raise ExecError("COALESCE expects at least 1 argument")
    for val in args:
        if val is not None:
            return val
    return None


def _fn_ifnull(args: list[Any]) -> Any:
    if len(args) != 2:
        raise ExecError("IFNULL expects exactly 2 arguments")
    return args[1] if args[0] is None else args[0]


def _fn_abs(args: list[Any]) -> Any:
    if len(args) != 1:
        raise ExecError("ABS expects exactly 1 argument")
    return None if args[0] is None else abs(args[0])


def _fn_round(args: list[Any]) -> Any:
    if len(args) not in (1, 2):
        raise ExecError("ROUND expects 1 or 2 arguments")
    if args[0] is None:
        return None
    ndigits = int(args[1]) if len(args) == 2 and args[1] is not None else 0
    return round(args[0], ndigits)


def _fn_concat(args: list[Any]) -> Any:
    return "".join("" if a is None else str(a) for a in args)


SCALAR_FUNCTIONS: dict[str, Callable[[list[Any]], Any]] = {
    "UPPER": _fn_upper,
    "LOWER": _fn_lower,
    "LEN": _fn_len,
    "COALESCE": _fn_coalesce,
    "IFNULL": _fn_ifnull,
    "ABS": _fn_abs,
    "ROUND": _fn_round,
    "CONCAT": _fn_concat,
}


def call_function(name: str, args: list[Any]) -> Any:
    """Invoke a registered scalar function by case-insensitive name."""
    fn = SCALAR_FUNCTIONS.get(name.upper())
    if fn is None:
        raise ExecError(f"Unknown scalar function: {name!r}")
    return fn(args)
