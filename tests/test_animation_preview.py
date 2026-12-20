"""Headless tests for animation modes, cache, and latest-wins scheduling."""
import io

import numpy as np
from PIL import Image

from hexglitcher.engine.animation import (
    AnimationMode,
    DiskPreviewSequenceCache,
    FrameSequence,
    FrameSequenceConfig,
    PreviewFrameCache,
    frame_cache_key,
    sequence_cache_key,
)
from hexglitcher.engine.document import Document
from hexglitcher.engine.animation_rules import AnimationRule
from hexglitcher.engine.evolution import EvolutionEngine
from hexglitcher.engine.animation_rules import AnimationRule
from hexglitcher.engine.layer import SourceImage
from hexglitcher.engine.operation import Operation
from hexglitcher.engine.operation import Operation
from hexglitcher.render.latest_request import LatestRequestMailbox
from hexglitcher.ops import register_builtin_ops

register_builtin_ops()


def _document():
    y, x = np.mgrid[:48, :48]
    rgb = np.stack(((x * 5) % 256, (y * 5) % 256, ((x + y) * 3) % 256), axis=-1).astype(np.uint8)
    stream = io.BytesIO()
    Image.fromarray(rgb).save(stream, format="PNG")
    doc = Document.from_source(SourceImage(stream.getvalue(), ".png"))
    layer = doc.duplicate_layer(0)
    op = Operation("pixel.noise", {"amount": 40, "seed": 13})
    op.uid = "b" * 32
    layer.ops = [op]
    return doc


def test_config_accepts_modes_and_rejects_bad_values():
    config = FrameSequenceConfig(mode="evolution", frames=12, fps=24, evolution_speed=1.5)
    assert config.mode is AnimationMode.EVOLUTION
    assert config.frames == 12 and config.fps == 24 and config.evolution_speed == 1.5
    for kwargs in ({"mode": "unknown"}, {"fps": 0}, {"evolution_speed": -1}):
        try:
            FrameSequenceConfig(**kwargs)
        except ValueError:
            continue
        raise AssertionError(f"invalid config was accepted: {kwargs}")
    large = FrameSequenceConfig(frames=2**80 + 1, fps=120)
    assert large.frames == 2**80 + 1 and large.fps == 120.0


def test_static_and_random_frames_are_repeatable_and_random_accessible():
    doc = _document()
    static = FrameSequence(doc, FrameSequenceConfig(frames=6, project_seed=99, mode="static"))
    assert np.array_equal(static.frame(2), static.frame(2))
    assert np.array_equal(static.frame(0), static.frame(5))

    random_sequence = FrameSequence(doc, FrameSequenceConfig(frames=6, project_seed=99, mode="random"))
    frame2 = random_sequence.frame(2)
    random_sequence.frame(0)
    random_sequence.frame(5)
    assert np.array_equal(frame2, random_sequence.frame(2))
    assert not np.array_equal(frame2, random_sequence.frame(3))


def test_evolution_speed_retraces_same_trajectory_at_four_speeds():
    doc = _document()
    at_same_phase = []
    # index / fps * speed == 0.5 seconds for each pair.
    for speed, index in ((0.25, 16), (0.5, 8), (1.0, 4), (2.0, 2)):
        sequence = FrameSequence(
            doc, FrameSequenceConfig(frames=17, project_seed=3, mode="evolution",
                                     fps=8, evolution_speed=speed))
        at_same_phase.append(sequence.frame(index))
    assert all(np.array_equal(at_same_phase[0], frame) for frame in at_same_phase[1:])


def test_all_modes_are_deterministic_in_forward_and_reverse_request_order():
    doc = _document()
    for mode in AnimationMode:
        op = doc.layers[1].ops[0]
        rules = ((AnimationRule(op.uid, "amount", 0, 255, speed=0.73),)
                 if mode is AnimationMode.EVOLUTION else None)
        config = FrameSequenceConfig(frames=8, project_seed=91, mode=mode,
                                     fps=8, evolution_speed=1.0,
                                     evolution_rules=rules)
        forward_sequence = FrameSequence(doc, config)
        forward = {index: forward_sequence.frame(index) for index in range(config.frames)}
        reverse_sequence = FrameSequence(doc, config)
        reverse = {index: reverse_sequence.frame(index)
                   for index in reversed(range(config.frames))}
        assert all(np.array_equal(forward[index], reverse[index]) for index in forward)
        unique = {frame.tobytes() for frame in forward.values()}
        if mode is AnimationMode.STATIC:
            assert len(unique) == 1
        else:
            assert len(unique) > 1


def test_all_supported_effects_vary_in_random_and_evolution_modes():
    effect_params = {
        "pixel.noise": {"amount": 70, "mono": False, "seed": 812},
        "pixel.channel_shift": {"shift_r": 12, "shift_g": -5, "shift_b": -12},
        "pixel.row_shift": {"axis": "rows", "mode": "random", "max_shift": 22,
                            "rate": 4.0, "seed": 812},
        "pixel.sort": {"direction": "horizontal", "by": "brightness", "low": 0.25,
                       "high": 0.8, "reverse": False},
        "decoder.wrong_width": {"width_delta": 8, "offset": 0, "channels": "3 (RGB)"},
        "decoder.planar": {"shift": 0},
    }
    for type_id, params in effect_params.items():
        rng = np.random.default_rng(42)
        pixels = rng.integers(0, 256, size=(64, 64, 3), dtype=np.uint8)
        stream = io.BytesIO()
        Image.fromarray(pixels).save(stream, format="PNG")
        doc = Document.from_source(SourceImage(stream.getvalue(), ".png"))
        doc.duplicate_layer(0)
        doc.layers[1].ops = [Operation(type_id, params)]
        op = doc.layers[1].ops[0]
        engine = EvolutionEngine()
        rules = []
        for key in engine.supported_parameters(type_id):
            spec = op.optype.spec(key)
            center = float(op.params[key])
            span = (float(spec.animation_span) if spec.animation_span is not None
                    else max((float(spec.max) - float(spec.min)) * 0.1, 0.1))
            rules.append(AnimationRule(
                op.uid, key, max(float(spec.min), center - span),
                min(float(spec.max), center + span), speed=0.71 + len(rules) * 0.19,
                behavior="random-smooth" if key == "amount" else "ping-pong"))
        doc.evolution_rules = rules
        for mode in (AnimationMode.STATIC, AnimationMode.RANDOM, AnimationMode.EVOLUTION):
            sequence = FrameSequence(
                doc, FrameSequenceConfig(frames=9, project_seed=812, mode=mode,
                                         fps=2, evolution_speed=1.0))
            unique = {sequence.frame(index).tobytes() for index in range(9)}
            if mode is AnimationMode.STATIC:
                assert len(unique) == 1, type_id
            else:
                assert len(unique) > 1, (type_id, mode)


def test_disk_preview_sequence_cache_reloads_evicted_frames_and_cleans_up(tmp_path):
    cache = DiskPreviewSequenceCache("sequence", 3, memory_bytes=16,
                                     parent_dir=str(tmp_path))
    frames = [np.full((2, 2, 4), i, dtype=np.uint8) for i in range(3)]
    for index, frame in enumerate(frames):
        cache.put(index, frame, index != 1)
    assert cache.has(0) and cache.has(2)
    loaded, decoded_ok = cache.get(0)  # frame zero was evicted from the RAM LRU
    assert np.array_equal(loaded, frames[0]) and decoded_ok
    loaded, decoded_ok = cache.get(1)
    assert np.array_equal(loaded, frames[1]) and not decoded_ok
    cache.mark_ready()
    assert cache.ready
    directory = cache.directory
    cache.cleanup()
    import os
    assert not os.path.exists(directory)


def test_complete_sequence_cache_key_includes_every_render_setting():
    doc = _document()
    base = FrameSequenceConfig(frames=20, project_seed=10, mode="random", fps=12)
    assert sequence_cache_key(doc, base) != sequence_cache_key(
        doc, FrameSequenceConfig(frames=21, project_seed=10, mode="random", fps=12))
    assert sequence_cache_key(doc, base) != sequence_cache_key(
        doc, FrameSequenceConfig(frames=20, project_seed=10, mode="evolution", fps=12))


def test_cache_key_tracks_only_settings_that_affect_output():
    doc = _document()
    base = FrameSequenceConfig(frames=20, project_seed=10, mode="static", fps=12, evolution_speed=1)
    irrelevant = FrameSequenceConfig(frames=40, project_seed=10, mode="static", fps=30, evolution_speed=4)
    assert frame_cache_key(doc, base, 2) == frame_cache_key(doc, irrelevant, 2)
    assert frame_cache_key(doc, base, 2) != frame_cache_key(
        doc, FrameSequenceConfig(project_seed=11, mode="static"), 2)
    evo = FrameSequenceConfig(mode="evolution", project_seed=10, evolution_speed=1)
    evo_fast = FrameSequenceConfig(mode="evolution", project_seed=10, evolution_speed=2)
    assert frame_cache_key(doc, evo, 2) != frame_cache_key(doc, evo_fast, 2)


def test_evolution_rule_changes_invalidate_sequence_and_frame_keys():
    doc = _document()
    op = doc.layers[1].ops[0]
    rule = AnimationRule(op.uid, "amount", 10, 200, speed=1.0, uid="rule-a")
    doc.evolution_rules = [rule]
    config = FrameSequenceConfig(mode="evolution", project_seed=5)
    key = sequence_cache_key(doc, config)
    frame_key = frame_cache_key(doc, config, 2)
    doc.evolution_rules = [AnimationRule(op.uid, "amount", 10, 200,
                                         speed=2.0, uid="rule-a")]
    assert sequence_cache_key(doc, config) != key
    assert frame_cache_key(doc, config, 2) != frame_key
    static = FrameSequenceConfig(mode="static", project_seed=5)
    static_key = sequence_cache_key(doc, static)
    static_frame_key = frame_cache_key(doc, static, 2)
    doc.evolution_rules = [AnimationRule(op.uid, "amount", 10, 200,
                                         speed=3.0, uid="rule-a")]
    assert sequence_cache_key(doc, static) == static_key
    assert frame_cache_key(doc, static, 2) == static_frame_key


def test_evolution_rules_remain_active_with_gif_parameter_sweep():
    doc = _document()
    op = Operation("pixel.sort", {"low": 0.25, "high": 0.8})
    doc.layers[1].ops = [op]
    doc.evolution_rules = [
        AnimationRule(op.uid, "low", 0.1, 0.9, speed=0.4, uid="low"),
        AnimationRule(op.uid, "high", 0.7, 0.9, speed=1.0, uid="high"),
    ]

    class CaptureRenderer:
        def __init__(self):
            self.documents = []

        def render(self, document, max_dim=None):
            self.documents.append(document)
            return np.zeros((1, 1, 4), dtype=np.uint8), True

    sweep = {"layer": 1, "op_uid": op.uid, "param": "low", "start": 0.2, "end": 0.6}
    config = FrameSequenceConfig(frames=2, project_seed=3, mode="evolution", fps=1,
                                 sweep=tuple(sweep.items()))
    renderer = CaptureRenderer()
    sequence = FrameSequence(doc, config, renderer)
    sequence.frame(0)
    sequence.frame(1)
    params = [frame.layers[1].ops[0].params for frame in renderer.documents]
    assert [entry["low"] for entry in params] == [0.2, 0.6]
    assert [entry["high"] for entry in params] == [0.7, 0.9]


def test_preview_frame_cache_is_bounded_and_lru():
    cache = PreviewFrameCache(max_bytes=32)
    cache.put(("a",), np.zeros((2, 2, 4), dtype=np.uint8))
    cache.put(("b",), np.ones((2, 2, 4), dtype=np.uint8))
    assert cache.get(("a",)) is not None
    cache.put(("c",), np.full((2, 2, 4), 2, dtype=np.uint8))
    assert cache.get(("a",)) is not None
    assert cache.get(("b",)) is None
    assert cache.bytes_used <= 32
    cache.put(("large",), np.zeros((3, 3, 4), dtype=np.uint8))
    assert cache.get(("large",)) is None


def test_latest_request_mailbox_coalesces_and_invalidates_old_results():
    mailbox = LatestRequestMailbox[str]()
    first, should_queue = mailbox.submit("first")
    assert should_queue
    second, should_queue = mailbox.submit("second")
    assert not should_queue
    assert not mailbox.is_current(first)
    assert mailbox.take() == (second, "second")
    third, should_queue = mailbox.submit("third")
    assert should_queue
    mailbox.invalidate()
    assert not mailbox.is_current(third)
    assert mailbox.take() is None


def test_large_frame_indices_are_order_independent():
    doc = _document()
    config = FrameSequenceConfig(frames=2**32 + 10, project_seed=33, mode="random")
    sequence = FrameSequence(doc, config)
    high = sequence.frame(2**31 + 7)
    low = sequence.frame(3)
    assert np.array_equal(high, sequence.frame(2**31 + 7))
    assert np.array_equal(low, sequence.frame(3))
