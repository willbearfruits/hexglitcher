"""Deterministic, order-independent parameter evolution for headless rendering.

This prototype evaluates continuous parameter envelopes without changing the
registered effects. A returned document is a private snapshot suitable for the
existing :class:`RenderEngine`.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from .document import Document
from .animation_rules import AnimationBehavior, AnimationCurve, AnimationRule
from ..ops import register_builtin_ops


@dataclass(frozen=True)
class EvolutionTarget:
    """Animate one supported operation parameter.

    ``depth`` scales a parameter-specific excursion (see ``_AMPLITUDE``), around
    its current value. ``frequency`` scales evolution time.
    """
    operation_uid: str
    parameter: str
    depth: float = 0.25
    frequency: float = 1.0

    def __post_init__(self) -> None:
        if not self.operation_uid or not self.parameter:
            raise ValueError("operation_uid and parameter are required")
        if not math.isfinite(self.depth) or self.depth < 0:
            raise ValueError("depth must be finite and non-negative")
        if not math.isfinite(self.frequency) or self.frequency < 0:
            raise ValueError("frequency must be finite and non-negative")


@dataclass(frozen=True)
class EvolutionConfig:
    """Immutable controls for a reproducible evaluation."""
    base_seed: int = 0
    time_seconds: float = 0.0
    speed: float = 1.0
    targets: tuple[EvolutionTarget, ...] = ()
    rules: tuple[AnimationRule, ...] = ()

    def __post_init__(self) -> None:
        if not math.isfinite(self.time_seconds):
            raise ValueError("time_seconds must be finite")
        if not math.isfinite(self.speed) or self.speed < 0:
            raise ValueError("speed must be finite and non-negative")
        object.__setattr__(self, "targets", tuple(self.targets))
        object.__setattr__(self, "rules", tuple(self.rules))


_SUPPORTED: dict[tuple[str, str], float] = {
    ("pixel.noise", "amount"): 40.0,
    ("pixel.channel_shift", "shift_r"): 32.0,
    ("pixel.channel_shift", "shift_g"): 32.0,
    ("pixel.channel_shift", "shift_b"): 32.0,
    ("pixel.row_shift", "max_shift"): 30.0,
    ("pixel.row_shift", "rate"): 4.0,
    ("pixel.sort", "low"): 0.15,
    ("pixel.sort", "high"): 0.15,
    # Keep width fixed: changing row stride changes decode geometry abruptly.
    ("decoder.wrong_width", "offset"): 16.0,
    ("decoder.planar", "shift"): 4096.0,
}

# Excursion units are selected for visible but controllable movement. A common
# fraction of the full ParamSpec range is unsuitable: e.g. row_shift.rate has a
# 399.9-wide range while useful evolution is usually only a few cycles.
class EvolutionEngine:
    """Evaluate any time independently, then optionally render via RenderEngine.

    The value-noise lattice is derived with BLAKE2, so values do not depend on
    Python's randomized hash or on the order in which frames are requested.
    Memory use is constant in the number of frames: only the two surrounding
    lattice values are needed for each sample.
    """

    @staticmethod
    def supported_parameters(type_id: str) -> frozenset[str]:
        register_builtin_ops()
        from .operation import OP_REGISTRY
        optype = OP_REGISTRY.get(type_id)
        if optype is None:
            return frozenset()
        return frozenset(spec.key for spec in optype.params
                         if spec.animatable and spec.kind in ("int", "float")
                         and spec.min is not None and spec.max is not None)

    @staticmethod
    def _coordinate(time_seconds: float, speed: float, phase: float) -> Fraction:
        """Calculate an unbounded but finite phase without float multiplication overflow."""
        return (Fraction(Decimal(str(time_seconds))) * Fraction(Decimal(str(speed)))
                + Fraction(Decimal(str(phase))))

    @classmethod
    def _random_smooth(cls, seed: int, uid: str, parameter: str,
                       coordinate: Fraction) -> float:
        left = coordinate.numerator // coordinate.denominator
        fraction = float(Fraction(coordinate.numerator % coordinate.denominator,
                                  coordinate.denominator))
        fade = fraction * fraction * fraction * (fraction * (fraction * 6.0 - 15.0) + 10.0)
        a = cls._lattice(seed, uid, parameter, left)
        b = cls._lattice(seed, uid, parameter, left + 1)
        return a + (b - a) * fade

    @staticmethod
    def _curve(value: float, curve: AnimationCurve) -> float:
        value = min(1.0, max(0.0, value))
        if curve is AnimationCurve.SINE:
            return 0.5 - 0.5 * math.cos(math.pi * value)
        if curve is AnimationCurve.SMOOTH:
            return value * value * (3.0 - 2.0 * value)
        return value

    @classmethod
    def evaluate_rule(cls, rule: AnimationRule, base_seed: int,
                      time_seconds: float, spec) -> float | int:
        """Evaluate one generic numeric rule at any time, independent of order."""
        if spec.kind not in ("int", "float") or not spec.animatable:
            raise ValueError(f"{spec.key} is not marked as an animatable numeric parameter")
        expected_interpolation = "nearest" if spec.kind == "int" else "linear"
        if spec.interpolation != expected_interpolation:
            raise ValueError(f"unsupported interpolation strategy: {spec.interpolation!r}")
        if (spec.min is not None and rule.minimum < float(spec.min)
                or spec.max is not None and rule.maximum > float(spec.max)):
            raise ValueError(f"animation range for {spec.key} exceeds its parameter bounds")
        coordinate = cls._coordinate(time_seconds, rule.speed, rule.phase)
        if rule.behavior is AnimationBehavior.RANDOM_SMOOTH:
            identity = f"{rule.operation_uid}\0{rule.parameter}\0{rule.uid}"
            normalized = (cls._random_smooth(base_seed, identity, rule.parameter,
                                             coordinate) + 1.0) * 0.5
        elif rule.behavior is AnimationBehavior.LOOP:
            normalized = float(coordinate % 1)
        else:
            phase = float(coordinate % 2)
            normalized = phase if phase <= 1.0 else 2.0 - phase
        normalized = cls._curve(normalized, rule.curve)
        value = rule.minimum + (rule.maximum - rule.minimum) * normalized
        if spec.kind == "int":
            value = int(round(value))
        return spec.clamp(value)

    @staticmethod
    def _lattice(seed: int, uid: str, parameter: str, index: int) -> float:
        payload = f"hexglitcher-evolution-v1\0{seed}\0{uid}\0{parameter}\0{index}".encode("utf-8")
        bits = int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "big")
        return (bits / ((1 << 64) - 1)) * 2.0 - 1.0

    @classmethod
    def sample(cls, seed: int, uid: str, parameter: str, time_seconds: float) -> float:
        """Smooth deterministic value in [-1, 1] at an arbitrary time."""
        if not math.isfinite(time_seconds):
            raise ValueError("time_seconds must be finite")
        left = math.floor(time_seconds)
        x = time_seconds - left
        # Quintic fade has zero first and second derivatives at lattice points.
        fade = x * x * x * (x * (x * 6.0 - 15.0) + 10.0)
        a = cls._lattice(seed, uid, parameter, left)
        b = cls._lattice(seed, uid, parameter, left + 1)
        return a + (b - a) * fade

    def evaluate_document(self, document: Document, config: EvolutionConfig) -> Document:
        """Return an evolved deep snapshot; the source document is not mutated."""
        register_builtin_ops()
        result = document.snapshot()
        by_uid = {op.uid: op for layer in result.layers for op in layer.ops}
        seen: set[tuple[str, str]] = set()
        for target in config.targets:
            identity = (target.operation_uid, target.parameter)
            if identity in seen:
                raise ValueError(f"duplicate evolution target: {identity}")
            seen.add(identity)
            op = by_uid.get(target.operation_uid)
            if op is None:
                continue
            if target.parameter not in self.supported_parameters(op.type_id):
                continue
            spec = op.optype.spec(target.parameter)
            if spec is None or spec.min is None or spec.max is None:
                continue
            center = float(op.params[target.parameter])
            radius = _SUPPORTED.get((op.type_id, target.parameter), 1.0) * target.depth
            phase = config.time_seconds * config.speed * target.frequency
            sample = self.sample(config.base_seed, op.uid, target.parameter, phase)
            origin = self.sample(config.base_seed, op.uid, target.parameter, 0.0)
            trajectory = (sample - origin) * 0.5
            # Anchor frame zero to the configured value. Near a parameter
            # boundary, keep motion on the available side instead of clamping
            # half the trajectory into a visually static plateau.
            room_below = center - float(spec.min)
            room_above = float(spec.max) - center
            if room_below < radius:
                offset = abs(trajectory) * min(radius, room_above)
            elif room_above < radius:
                offset = -abs(trajectory) * min(radius, room_below)
            else:
                offset = trajectory * radius
            value = center + offset
            if spec.kind == "int":
                value = int(round(value))
            op.params[target.parameter] = spec.clamp(value)
            # The legacy random row shift draws a fresh discrete row pattern.
            # An evolution-only field seed/time lets that one effect sample a
            # stable 2D noise field without changing its ordinary render path.
            if op.type_id == "pixel.row_shift" and op.params.get("mode") == "random":
                op.params["_evolution_row_field"] = (
                    config.base_seed, op.uid, config.time_seconds * config.speed,
                    int(op.params.get("seed") or 0))
            if op.type_id == "pixel.noise" and target.parameter == "amount":
                # Keep the spatial noise field fixed while its envelope changes.
                op.params["_evolution_noise_seed"] = (config.base_seed, op.uid,
                                                       int(op.params.get("seed") or 0))
        for rule in config.rules:
            identity = (rule.operation_uid, rule.parameter)
            if identity in seen:
                raise ValueError(f"duplicate evolution target: {identity}")
            seen.add(identity)
            if not rule.enabled:
                continue
            op = by_uid.get(rule.operation_uid)
            if op is None:
                continue
            spec = op.optype.spec(rule.parameter)
            if spec is None or not spec.animatable:
                continue
            op.params[rule.parameter] = self.evaluate_rule(
                rule, config.base_seed, config.time_seconds, spec)
            if (op.type_id == "pixel.row_shift" and rule.parameter == "max_shift"
                    and op.params.get("mode") == "random"):
                op.params["_evolution_row_field"] = (
                    config.base_seed, op.uid,
                    self._coordinate(config.time_seconds, rule.speed, rule.phase),
                    int(op.params.get("seed") or 0))
            if op.type_id == "pixel.noise" and rule.parameter == "amount":
                op.params["_evolution_noise_seed"] = (
                    config.base_seed, op.uid, int(op.params.get("seed") or 0))

        return self.enforce_constraints(result)

    @staticmethod
    def enforce_constraints(document: Document) -> Document:
        """Apply declared operation-parameter constraints after animation/sweeps."""
        # Constraint metadata lets an effect remain valid while keeping each
        # parameter trajectory independent. ordered_pair is generic and is
        # declared by both endpoints in the operation's ParamSpecs.
        by_uid = {op.uid: op for layer in document.layers for op in layer.ops}
        for op in by_uid.values():
            groups: dict[str, list[str]] = {}
            for spec in op.optype.params:
                if spec.constraint:
                    groups.setdefault(spec.constraint, []).append(spec.key)
            for constraint, keys in groups.items():
                if constraint == "ordered_pair" and len(keys) == 2:
                    first, second = keys
                    if op.params[first] > op.params[second]:
                        op.params[first], op.params[second] = op.params[second], op.params[first]
        return document

    def render(self, document: Document, config: EvolutionConfig, render_engine=None,
               max_dim: int | None = None):
        """Evaluate and render a frame with the existing engine (lazy import)."""
        if render_engine is None:
            from .pipeline import RenderEngine
            render_engine = RenderEngine()
        return render_engine.render(self.evaluate_document(document, config), max_dim=max_dim)

    def evaluate_frame(self, document: Document, config: EvolutionConfig,
                       frame_index: int, fps: float) -> Document:
        """Convenience for deterministic indexed access to a time-based sequence."""
        if frame_index < 0 or not math.isfinite(fps) or fps <= 0:
            raise ValueError("frame_index must be >= 0 and fps must be positive")
        from dataclasses import replace
        return self.evaluate_document(document, replace(config, time_seconds=frame_index / fps))
