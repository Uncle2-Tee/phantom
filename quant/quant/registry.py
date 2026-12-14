"""Strategy catalog: look up, validate parameters, and describe strategies (the backend and dashboard use this)."""
from __future__ import annotations

from dataclasses import asdict

from .models import PRESETS
from .strategies import ALL, Strategy
from .strategies.base import coerce_params

REGISTRY: dict[str, type[Strategy]] = {cls.name: cls for cls in ALL}
TIMEFRAMES = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}


def names() -> list[str]:
    return list(REGISTRY)


def get(name: str) -> type[Strategy]:
    if name not in REGISTRY:
        raise ValueError(f"unknown strategy '{name}'")
    return REGISTRY[name]


def validate(name: str, params: dict | None) -> dict:
    """Clean parameters or raise ValueError. Also constructs the strategy once, so cross-parameter rules are checked."""
    cls = get(name)
    clean = coerce_params(cls.params, params or {})
    cls(**clean)
    return clean


def create(name: str, params: dict | None = None) -> Strategy:
    return get(name)(**(params or {}))


def catalog() -> list[dict]:
    out = []
    for cls in REGISTRY.values():
        out.append({
            "name": cls.name, "title": cls.title, "description": cls.description,
            "provenance": cls.provenance, "fidelity": cls.fidelity, "needs_ticks": cls.needs_ticks,
            "params": [{k: v for k, v in asdict(p).items() if v is not None and v != ""} | {"choices": list(p.choices) if p.choices else None}
                       for p in cls.params],
        })
    return out


def instruments() -> list[str]:
    return list(PRESETS)
