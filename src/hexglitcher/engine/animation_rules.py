"""Immutable per-parameter animation rules persisted with a document."""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from enum import Enum


class AnimationBehavior(str, Enum):
    PING_PONG = "ping-pong"
    LOOP = "loop"
    RANDOM_SMOOTH = "random-smooth"


class AnimationCurve(str, Enum):
    LINEAR = "linear"
    SINE = "sine"
    SMOOTH = "smooth"


@dataclass(frozen=True)
class AnimationRule:
    """One independent trajectory attached to one operation instance/parameter."""

    operation_uid: str
    parameter: str
    minimum: float
    maximum: float
    speed: float = 1.0
    behavior: AnimationBehavior | str = AnimationBehavior.PING_PONG
    curve: AnimationCurve | str = AnimationCurve.LINEAR
    phase: float = 0.0
    enabled: bool = True
    uid: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        if not self.operation_uid or not self.parameter or not self.uid:
            raise ValueError("operation_uid, parameter, and rule uid are required")
        for key in ("minimum", "maximum", "speed", "phase"):
            value = float(getattr(self, key))
            if not math.isfinite(value):
                raise ValueError(f"{key} must be finite")
            object.__setattr__(self, key, value)
        if self.minimum > self.maximum:
            raise ValueError("minimum must be less than or equal to maximum")
        if self.speed < 0:
            raise ValueError("speed must be non-negative")
        try:
            object.__setattr__(self, "behavior", AnimationBehavior(self.behavior))
            object.__setattr__(self, "curve", AnimationCurve(self.curve))
        except ValueError as exc:
            raise ValueError(f"unknown animation behavior or curve: {exc}") from exc
        object.__setattr__(self, "enabled", bool(self.enabled))

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "operation_uid": self.operation_uid,
            "parameter": self.parameter,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "speed": self.speed,
            "behavior": self.behavior.value,
            "curve": self.curve.value,
            "phase": self.phase,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AnimationRule":
        return cls(**data)
