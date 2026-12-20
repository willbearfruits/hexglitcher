"""Deterministic, GUI-independent generation of animation frames."""
from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import tempfile
from fractions import Fraction
from collections import OrderedDict
from dataclasses import dataclass
from enum import Enum
from threading import Event, RLock
from typing import Callable, Iterator, Optional

import numpy as np

from .document import Document
from .evolution import EvolutionConfig, EvolutionEngine, EvolutionTarget
from .animation_rules import AnimationRule
from .video import SourceVideo
from .pipeline import RenderEngine


class GenerationCancelled(Exception):
    """Raised when a caller cancels frame generation."""


class AnimationMode(str, Enum):
    STATIC = "static"
    RANDOM = "random"
    EVOLUTION = "evolution"


@dataclass(frozen=True)
class FrameSequenceConfig:
    """Immutable controls for a reproducible frame sequence.

    ``project_seed`` defaults to the document seed. In seed-sweep mode the
    historical export contract is retained: frame index is added to the
    document seed and each explicitly seeded operation. For operations without
    their own seed, RenderEngine derives the random stream from project seed
    and operation UID. Thus arbitrary frame access does not depend on render
    order.
    """

    frames: int = 24
    project_seed: Optional[int] = None
    max_dim: Optional[int] = None
    sweep: Optional[tuple[tuple[str, object], ...]] = None
    mode: AnimationMode | str = AnimationMode.RANDOM
    fps: float = 12.0
    evolution_speed: float = 1.0
    evolution_targets: Optional[tuple[EvolutionTarget, ...]] = None
    evolution_rules: Optional[tuple[AnimationRule, ...]] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "frames", max(2, int(self.frames)))
        if self.max_dim is not None:
            object.__setattr__(self, "max_dim", max(1, int(self.max_dim)))
        if self.sweep is not None:
            object.__setattr__(self, "sweep", tuple(tuple(item) for item in self.sweep))
        try:
            object.__setattr__(self, "mode", AnimationMode(self.mode))
        except ValueError as exc:
            raise ValueError(f"unknown animation mode: {self.mode!r}") from exc
        try:
            fps = float(self.fps)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("fps must be finite and greater than zero") from exc
        if not np.isfinite(fps) or fps <= 0:
            raise ValueError("fps must be finite and greater than zero")
        object.__setattr__(self, "fps", fps)
        if not np.isfinite(self.evolution_speed) or self.evolution_speed < 0:
            raise ValueError("evolution_speed must be finite and non-negative")
        if self.evolution_targets is not None:
            object.__setattr__(self, "evolution_targets", tuple(self.evolution_targets))
        if self.evolution_rules is not None:
            object.__setattr__(self, "evolution_rules", tuple(self.evolution_rules))

    @classmethod
    def from_options(cls, frames: int = 24, project_seed: Optional[int] = None,
                     max_dim: Optional[int] = None, sweep: Optional[dict] = None,
                     mode: AnimationMode | str = AnimationMode.RANDOM,
                     fps: float = 12.0, evolution_speed: float = 1.0,
                     evolution_targets: Optional[tuple[EvolutionTarget, ...]] = None,
                     evolution_rules: Optional[tuple[AnimationRule, ...]] = None,
                     ) -> "FrameSequenceConfig":
        return cls(frames, project_seed, max_dim,
                   tuple(sweep.items()) if sweep is not None else None,
                   mode, fps, evolution_speed, evolution_targets, evolution_rules)


class FrameSequence:
    """A document snapshot and immutable settings that can render any frame."""

    def __init__(self, doc: Document, config: FrameSequenceConfig,
                 render_engine: Optional[RenderEngine] = None) -> None:
        self.config = config
        self._document = doc.snapshot()
        self._base_seed = (self._document.seed if config.project_seed is None
                           else int(config.project_seed))
        # Per-frame seeds make the LRU entries unique. Disable cross-frame
        # caching so a long sequence does not retain large pixel arrays.
        self._engine = render_engine or RenderEngine(max_cache=0)
        self._evolution = EvolutionEngine()
        self.last_decoded_ok = True

    def _video_frame(self, index: int) -> int:
        for src in self._document.sources.values():
            if isinstance(src, SourceVideo):
                # Sample the input clip at the requested preview time; hold its
                # last frame when the animation's configured duration is longer.
                return min(src.frame_count - 1,
                           max(0, int(round(index * src.fps / self.config.fps))))
        return 0

    def _randomize_frame_parameters(self, document: Document, index: int) -> None:
        """Apply stable per-op random settings for Random mode.

        Seeded effect fields retain the historical ``seed + frame index``
        behavior. Other registered controls use an operation-local RNG derived
        from the project seed, UID, and frame index, so even deterministic ops
        (such as channel shift or pixel sort) genuinely vary by frame.
        """
        for layer in document.layers:
            for op in layer.ops:
                payload = f"hexglitcher-random-frame-v1\0{self._base_seed}\0{op.uid}\0{index}".encode()
                seed = int.from_bytes(hashlib.blake2b(payload, digest_size=16).digest(), "big")
                rng = random.Random(seed)
                for spec in op.optype.params:
                    key = spec.key
                    value = op.params.get(key)
                    if spec.kind == "seed":
                        if value is not None:
                            op.params[key] = int(value) + index
                    elif spec.kind in ("int", "float") and spec.min is not None and spec.max is not None:
                        lo, hi = float(spec.min), float(spec.max)
                        if lo == hi:
                            continue
                        if spec.kind == "int":
                            step = max(1, int(spec.step or 1))
                            first, last = int(lo), int(hi)
                            count = max(0, (last - first) // step)
                            op.params[key] = first + rng.randrange(count + 1) * step
                        else:
                            step = float(spec.step or 0.01)
                            count = max(1, round((hi - lo) / step))
                            units = rng.randrange(count + 1)
                            digits = max(0, min(12, len(str(step).partition(".")[2])))
                            op.params[key] = round(min(hi, lo + units * step), digits)
                    elif spec.kind == "choice" and spec.choices:
                        op.params[key] = rng.choice(spec.choices)
                    elif spec.kind == "bool":
                        op.params[key] = bool(rng.getrandbits(1))
                if op.type_id == "pixel.sort" and op.params["low"] > op.params["high"]:
                    op.params["low"], op.params["high"] = op.params["high"], op.params["low"]

    def _apply_sweep(self, document: Document, index: int) -> None:
        sweep = dict(self.config.sweep or ())
        t = float(Fraction(index, self.config.frames - 1))
        value = float(sweep["start"]) + (float(sweep["end"]) - float(sweep["start"])) * t
        try:
            layer = document.layers[int(sweep["layer"])]
        except (IndexError, KeyError, TypeError, ValueError):
            layer = None
        if layer is not None:
            for op in layer.ops:
                if op.uid == sweep.get("op_uid"):
                    key = str(sweep["param"])
                    spec = op.optype.spec(key)
                    op.params[key] = (int(round(value)) if spec and spec.kind in ("int", "seed")
                                      else value)
                    break

    def frame(self, index: int, cancel_event: Optional[Event] = None) -> np.ndarray:
        if not 0 <= int(index) < self.config.frames:
            raise IndexError(f"frame index {index} outside 0..{self.config.frames - 1}")
        if cancel_event is not None and cancel_event.is_set():
            raise GenerationCancelled("Frame generation cancelled")

        snap = self._document.snapshot()
        index = int(index)
        snap.frame = self._video_frame(index)
        if self.config.sweep is not None and self.config.mode is not AnimationMode.EVOLUTION:
            self._apply_sweep(snap, index)
        elif self.config.mode is AnimationMode.RANDOM:
            snap.seed = self._base_seed + index
            self._randomize_frame_parameters(snap, index)
        elif self.config.mode is AnimationMode.STATIC:
            snap.seed = self._base_seed
        else:
            snap.seed = self._base_seed
            targets = self.config.evolution_targets or ()
            rules = (self.config.evolution_rules if self.config.evolution_rules is not None
                     else tuple(snap.evolution_rules))
            evolution = EvolutionConfig(
                base_seed=self._base_seed,
                time_seconds=index / self.config.fps,
                speed=self.config.evolution_speed,
                targets=targets,
                rules=rules,
            )
            snap = self._evolution.evaluate_document(snap, evolution)
            if self.config.sweep is not None:
                self._apply_sweep(snap, index)
                self._evolution.enforce_constraints(snap)

        rgba, ok = self._engine.render(snap, max_dim=self.config.max_dim)
        if rgba is None:
            raise RuntimeError("Nothing to export (no decodable image).")
        self.last_decoded_ok = ok
        if cancel_event is not None and cancel_event.is_set():
            raise GenerationCancelled("Frame generation cancelled")
        return rgba

    def iter_frames(self, cancel_event: Optional[Event] = None,
                    progress: Optional[Callable[[int, int], None]] = None
                    ) -> Iterator[tuple[int, np.ndarray]]:
        for index in range(self.config.frames):
            if cancel_event is not None and cancel_event.is_set():
                raise GenerationCancelled("Frame generation cancelled")
            rgba = self.frame(index, cancel_event)
            if progress is not None:
                progress(index + 1, self.config.frames)
            yield index, rgba


def document_fingerprint(document: Document, *, include_evolution_rules: bool = True) -> str:
    """Stable fingerprint of render-relevant document state and source bytes."""
    recipe = document.to_dict(embed_sources=False)
    if not include_evolution_rules:
        recipe.pop("evolution_rules", None)
    payload = {
        "recipe": recipe,
        "seed": document.seed,
        "operation_uids": [[op.uid for op in layer.ops] for layer in document.layers],
        "sources": sorted((sid, src.content_hash) for sid, src in document.sources.items()
                          if not isinstance(src, SourceVideo)),
        "video_sources": sorted(
            (sid, src.path, _video_source_signature(src.path))
            for sid, src in document.sources.items() if isinstance(src, SourceVideo)),
    }
    return hashlib.blake2b(json.dumps(payload, sort_keys=True, default=repr,
                                      separators=(",", ":")).encode(), digest_size=16).hexdigest()


def _video_source_signature(path: str) -> tuple:
    try:
        stat = os.stat(path)
        return stat.st_size, stat.st_mtime_ns
    except OSError:
        return None


def sequence_cache_key(document: Document, config: FrameSequenceConfig) -> str:
    """Identity for a complete rendered preview, including sequence-wide settings."""
    mode = config.mode.value
    payload = {
        "document": document_fingerprint(
            document, include_evolution_rules=mode == AnimationMode.EVOLUTION.value),
        "frames": config.frames,
        "fps": config.fps,
        "mode": config.mode.value,
        "project_seed": config.project_seed,
        "speed": config.evolution_speed,
        "max_dim": config.max_dim,
        "sweep": config.sweep,
        "targets": config.evolution_targets,
        "rules": config.evolution_rules if mode == AnimationMode.EVOLUTION.value else None,
    }
    return hashlib.blake2b(json.dumps(payload, sort_keys=True, default=repr,
                                      separators=(",", ":")).encode(), digest_size=20).hexdigest()


def frame_cache_key(document: Document, config: FrameSequenceConfig,
                    index: int) -> tuple:
    """Key by all settings that affect this frame, omitting irrelevant controls."""
    video = next((src for src in document.sources.values() if isinstance(src, SourceVideo)), None)
    mode = config.mode.value
    source_frame = (min(video.frame_count - 1, max(0, int(round(index * video.fps / config.fps))))
                    if video is not None else 0)
    key = [document_fingerprint(document,
                                include_evolution_rules=mode == AnimationMode.EVOLUTION.value),
           mode, config.project_seed,
           (int(index) if mode != AnimationMode.STATIC.value else 0),
           source_frame, config.max_dim]
    if mode == AnimationMode.EVOLUTION.value:
        key.extend((config.fps, config.evolution_speed, config.evolution_targets,
                    config.evolution_rules if mode == AnimationMode.EVOLUTION.value else None))
    if config.sweep is not None:
        key.append(config.sweep)
    return tuple(key)


class PreviewFrameCache:
    """Byte-bounded LRU holding only rendered preview arrays."""
    def __init__(self, max_bytes: int = 64 * 1024 * 1024) -> None:
        self.max_bytes = max(0, int(max_bytes))
        self._items: OrderedDict[tuple, tuple[np.ndarray, bool]] = OrderedDict()
        self._bytes = 0

    @property
    def bytes_used(self) -> int:
        return self._bytes

    def get(self, key: tuple) -> Optional[tuple[np.ndarray, bool]]:
        entry = self._items.get(key)
        if entry is not None:
            self._items.move_to_end(key)
        return entry

    def put(self, key: tuple, frame: np.ndarray, decoded_ok: bool = True) -> None:
        old = self._items.pop(key, None)
        if old is not None:
            self._bytes -= old[0].nbytes
        if frame.nbytes > self.max_bytes:
            return
        cached = np.ascontiguousarray(frame).copy()
        cached.setflags(write=False)
        self._items[key] = (cached, bool(decoded_ok))
        self._bytes += cached.nbytes
        while self._bytes > self.max_bytes and self._items:
            _, (evicted, _ok) = self._items.popitem(last=False)
            self._bytes -= evicted.nbytes

    def clear(self) -> None:
        self._items.clear()
        self._bytes = 0


class DiskPreviewSequenceCache:
    """Temporary disk-backed frame sequence with a byte-bounded memory LRU.

    Frames are exact RGBA NPY payloads, written atomically. Partial sequences
    survive cancellation for a retry during this application's lifetime.
    """

    def __init__(self, key: str, frames: int, memory_bytes: int = 64 * 1024 * 1024,
                 parent_dir: Optional[str] = None) -> None:
        self.key = str(key)
        self.frames = int(frames)
        self._temp = tempfile.TemporaryDirectory(prefix="hexglitcher-preview-",
                                                 dir=parent_dir)
        self.directory = self._temp.name
        self._memory = PreviewFrameCache(memory_bytes)
        self._lock = RLock()
        self._ready = False
        self._closed = False

    @property
    def ready(self) -> bool:
        with self._lock:
            return self._ready

    def path(self, index: int) -> str:
        return os.path.join(self.directory, f"frame_{int(index):012d}.npz")

    def has(self, index: int) -> bool:
        with self._lock:
            return (not self._closed and 0 <= int(index) < self.frames
                    and os.path.isfile(self.path(index)))

    def put(self, index: int, rgba: np.ndarray, decoded_ok: bool) -> None:
        index = int(index)
        if not 0 <= index < self.frames:
            raise IndexError(index)
        target = self.path(index)
        temporary = target + f".{os.getpid()}.tmp"
        with self._lock:
            if self._closed:
                raise RuntimeError("preview cache has been closed")
            try:
                with open(temporary, "wb") as out:
                    np.savez(out, rgba=np.ascontiguousarray(rgba),
                             decoded_ok=np.asarray(bool(decoded_ok)))
                os.replace(temporary, target)
            finally:
                if os.path.exists(temporary):
                    os.remove(temporary)
            self._memory.put((index,), rgba, decoded_ok)

    def get(self, index: int) -> Optional[tuple[np.ndarray, bool]]:
        index = int(index)
        key = (index,)
        with self._lock:
            if self._closed:
                return None
            hit = self._memory.get(key)
            if hit is not None:
                return hit
            path = self.path(index)
            if not os.path.isfile(path):
                return None
            try:
                with np.load(path, allow_pickle=False) as archive:
                    rgba = archive["rgba"]
                    decoded_ok = bool(archive["decoded_ok"])
            except (OSError, ValueError, KeyError):
                try:
                    os.remove(path)
                except OSError:
                    pass
                return None
            self._memory.put(key, rgba, decoded_ok)
            cached = self._memory.get(key)
            return cached if cached is not None else (rgba, decoded_ok)

    def mark_ready(self) -> None:
        with self._lock:
            self._ready = True

    def cleanup(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._memory.clear()
            self._temp.cleanup()
