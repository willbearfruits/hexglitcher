"""Deterministic, Qt-free evolution prototype tests."""
import io

import numpy as np
from PIL import Image

from hexglitcher.engine.document import Document
from hexglitcher.engine.animation_rules import AnimationBehavior, AnimationCurve, AnimationRule
from hexglitcher.engine.evolution import EvolutionConfig, EvolutionEngine, EvolutionTarget
from hexglitcher.engine.layer import SourceImage
from hexglitcher.engine.operation import Operation
from hexglitcher.engine.pipeline import RenderEngine
from hexglitcher.ops import register_builtin_ops

register_builtin_ops()


def _doc():
    pixels = np.zeros((24, 24, 3), dtype=np.uint8)
    pixels[..., 0] = np.arange(24, dtype=np.uint8)[None, :] * 10
    pixels[..., 1] = np.arange(24, dtype=np.uint8)[:, None] * 10
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    doc = Document.from_source(SourceImage(stream.getvalue(), ".png"))
    layer = doc.duplicate_layer(0)
    op = Operation("pixel.noise", {"amount": 80, "seed": 77})
    op.uid = "a" * 32
    layer.ops = [op]
    return doc, op


def test_value_noise_is_repeatable_continuous_and_order_independent():
    sample = EvolutionEngine.sample
    expected = sample(10, "uid", "amount", 1.234)
    sample(10, "uid", "amount", 9.0)
    assert sample(10, "uid", "amount", 1.234) == expected
    assert abs(sample(10, "uid", "amount", 1.2341) - expected) < 0.01
    assert sample(11, "uid", "amount", 1.234) != expected


def test_evaluated_document_is_repeatable_and_does_not_mutate_source():
    doc, op = _doc()
    engine = EvolutionEngine()
    config = EvolutionConfig(42, 0.8, 1.0, (EvolutionTarget(op.uid, "amount", 0.2),))
    a = engine.evaluate_document(doc, config)
    engine.evaluate_document(doc, EvolutionConfig(42, 2.4, 1.0, config.targets))
    b = engine.evaluate_document(doc, config)
    assert a.layers[1].ops[0].params == b.layers[1].ops[0].params
    assert doc.layers[1].ops[0].params["amount"] == 80


def test_seed_changes_evolved_result_and_speed_retraces_same_trajectory():
    doc, op = _doc()
    engine = EvolutionEngine()
    target = (EvolutionTarget(op.uid, "amount", 0.4),)
    one = engine.evaluate_document(doc, EvolutionConfig(1, 1.73, 1.0, target))
    same = engine.evaluate_document(doc, EvolutionConfig(1, 0.865, 2.0, target))
    other_seed = engine.evaluate_document(doc, EvolutionConfig(2, 1.73, 1.0, target))
    assert one.layers[1].ops[0].params["amount"] == same.layers[1].ops[0].params["amount"]
    assert one.layers[1].ops[0].params["amount"] != other_seed.layers[1].ops[0].params["amount"]
    assert one.layers[1].ops[0].params["seed"] == 77


def test_render_is_deterministic_and_target_changes_output():
    doc, op = _doc()
    evolution = EvolutionEngine()
    renderer = RenderEngine()
    baseline, _ = renderer.render(doc)
    config = EvolutionConfig(3, 0.83, 1, (EvolutionTarget(op.uid, "amount", 1.0),))
    a, _ = evolution.render(doc, config, renderer)
    b, _ = evolution.render(doc, config, renderer)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, baseline)


def test_unsupported_effect_parameter_is_ignored_and_indexed_frames_work():
    doc, op = _doc()
    engine = EvolutionEngine()
    unsupported = EvolutionConfig(3, 1.0, targets=(EvolutionTarget(op.uid, "seed", 1.0),))
    assert engine.evaluate_document(doc, unsupported).layers[1].ops[0].params["seed"] == 77
    indexed = engine.evaluate_frame(doc, EvolutionConfig(3, targets=(EvolutionTarget(op.uid, "amount"),)), 9, 12)
    timed = engine.evaluate_document(doc, EvolutionConfig(3, 0.75, targets=(EvolutionTarget(op.uid, "amount"),)))
    assert indexed.layers[1].ops[0].params == timed.layers[1].ops[0].params


def test_noise_evolution_keeps_a_fixed_spatial_pattern():
    doc, op = _doc()
    engine = EvolutionEngine()
    renderer = RenderEngine()
    target = (EvolutionTarget(op.uid, "amount", 0.5),)
    original, _ = renderer.render(doc)
    a, _ = engine.render(doc, EvolutionConfig(51, 0.2, 1, target), renderer)
    b, _ = engine.render(doc, EvolutionConfig(51, 0.7, 1, target), renderer)
    da = a[..., :3].astype(np.float32) - original[..., :3]
    db = b[..., :3].astype(np.float32) - original[..., :3]
    # Amplitude changes while the underlying per-pixel noise field is retained.
    correlation = np.corrcoef(da.ravel(), db.ravel())[0, 1]
    assert correlation > 0.9


def test_random_row_shift_evolution_is_continuous_and_speed_invariant():
    from hexglitcher.ops.pixel_ops import _row_temporal_noise

    rows = range(200)
    near_change = np.mean([abs(_row_temporal_noise(17, "fixed", row, 0.1)
                               - _row_temporal_noise(17, "fixed", row, 0.11)) for row in rows])
    far_change = np.mean([abs(_row_temporal_noise(17, "fixed", row, 0.1)
                              - _row_temporal_noise(17, "fixed", row, 1.0)) for row in rows])
    assert near_change < far_change * 0.1
    assert _row_temporal_noise(17, "fixed", 40, 0.3, 13) != _row_temporal_noise(17, "fixed", 40, 0.3, 14)

    doc, _ = _doc()
    layer = doc.layers[1]
    op = Operation("pixel.row_shift", {"mode": "random", "max_shift": 10, "seed": 13})
    layer.ops = [op]
    engine = EvolutionEngine()
    renderer = RenderEngine()
    target = (EvolutionTarget(op.uid, "max_shift", 0.5, 1.0),)
    near, _ = engine.render(doc, EvolutionConfig(17, 0.1, 1.0, target), renderer)
    far, _ = engine.render(doc, EvolutionConfig(17, 1.0, 1.0, target), renderer)
    same_phase, _ = engine.render(doc, EvolutionConfig(17, 0.05, 2.0, target), renderer)
    assert np.array_equal(near, same_phase)
    assert not np.array_equal(near, far)


def test_expanded_adapters_are_pixel_effects_and_legacy_render_is_unchanged():
    doc, _ = _doc()
    layer = doc.layers[1]
    op = Operation("pixel.sort", {"low": 0.2, "high": 0.9})
    layer.ops = [op]
    original, _ = RenderEngine().render(doc)
    no_evolution = EvolutionEngine().evaluate_document(doc, EvolutionConfig())
    expected = RenderEngine().render(no_evolution)[0]
    assert np.array_equal(original, expected)
    assert EvolutionEngine.supported_parameters("pixel.sort") == frozenset(("low", "high"))
    assert EvolutionEngine.supported_parameters("decoder.wrong_width") == frozenset(("offset",))
    assert EvolutionEngine.supported_parameters("decoder.planar") == frozenset(("shift",))
    assert EvolutionEngine.supported_parameters("jpeg.quant_scale") == frozenset(("factor",))


def test_independent_rules_for_parameters_and_instances_are_order_independent():
    doc, _ = _doc()
    first = Operation("pixel.sort", {"low": 0.2, "high": 0.8})
    second = Operation("pixel.sort", {"low": 0.25, "high": 0.75})
    doc.layers[1].ops = [first, second]
    rules = (
        AnimationRule(first.uid, "low", 0.1, 0.7, speed=0.5,
                      behavior="ping-pong", curve="sine", uid="low-a"),
        AnimationRule(first.uid, "high", 0.4, 0.95, speed=1.5,
                      behavior="random-smooth", curve="smooth", phase=0.35, uid="high-a"),
        AnimationRule(second.uid, "low", 0.0, 0.4, speed=2.0, phase=0.2, uid="low-b"),
    )
    engine = EvolutionEngine()
    config = EvolutionConfig(918, 0.7, rules=rules)
    expected = engine.evaluate_document(doc, config)
    engine.evaluate_document(doc, EvolutionConfig(918, 4.7, rules=rules))
    actual = engine.evaluate_document(doc, config)
    assert [op.params for op in expected.layers[1].ops] == [op.params for op in actual.layers[1].ops]
    assert first.uid != second.uid
    assert expected.layers[1].ops[0].params["low"] != expected.layers[1].ops[1].params["low"]
    assert expected.layers[1].ops[0].params["low"] <= expected.layers[1].ops[0].params["high"]
    changed = (AnimationRule(first.uid, "low", 0.1, 0.7, speed=3.0,
                             behavior="ping-pong", curve="sine", uid="low-a"), *rules[1:])
    changed_doc = engine.evaluate_document(doc, EvolutionConfig(918, 0.7, rules=changed))
    assert changed_doc.layers[1].ops[0].params["high"] == expected.layers[1].ops[0].params["high"]
    assert changed_doc.layers[1].ops[1].params["low"] == expected.layers[1].ops[1].params["low"]


def test_rule_behaviors_curves_disabled_zero_speed_and_huge_speed_are_stable():
    from dataclasses import replace

    op = Operation("pixel.sort")
    spec = op.optype.spec("low")
    engine = EvolutionEngine()
    ping = AnimationRule(op.uid, "low", 0.0, 1.0, speed=1.0, phase=0.0)
    assert engine.evaluate_rule(ping, 4, 0.0, spec) == 0.0
    assert engine.evaluate_rule(ping, 4, 0.5, spec) == 0.5
    assert engine.evaluate_rule(ping, 4, 1.0, spec) == 1.0
    assert engine.evaluate_rule(ping, 4, 1.5, spec) == 0.5
    loop = replace(ping, behavior=AnimationBehavior.LOOP)
    assert engine.evaluate_rule(loop, 4, 0.75, spec) == 0.75
    assert engine.evaluate_rule(loop, 4, 1.0, spec) == 0.0
    sine = replace(loop, curve=AnimationCurve.SINE)
    smooth = replace(loop, curve=AnimationCurve.SMOOTH)
    assert abs(engine.evaluate_rule(sine, 4, 0.25, spec) - 0.1464466) < 1e-6
    assert engine.evaluate_rule(smooth, 4, 0.25, spec) == 0.15625
    random_rule = replace(ping, behavior="random-smooth", curve="linear", uid="rnd")
    expected = engine.evaluate_rule(random_rule, 4, 123.456, spec)
    assert engine.evaluate_rule(random_rule, 4, 123.456, spec) == expected
    assert engine.evaluate_rule(random_rule, 5, 123.456, spec) != expected
    frozen = replace(random_rule, speed=0.0)
    assert engine.evaluate_rule(frozen, 4, 0.0, spec) == engine.evaluate_rule(frozen, 4, 1e200, spec)
    huge = replace(ping, speed=1e308)
    assert engine.evaluate_rule(huge, 4, 1e308, spec) == engine.evaluate_rule(huge, 4, 1e308, spec)
    assert isinstance(engine.evaluate_rule(huge, 4, 1e308, spec), float)

    integer_op = Operation("pixel.channel_shift")
    integer_spec = integer_op.optype.spec("shift_r")
    integer_rule = AnimationRule(integer_op.uid, "shift_r", -3, 4, speed=1.0)
    integer_value = engine.evaluate_rule(integer_rule, 4, 0.5, integer_spec)
    assert isinstance(integer_value, int)
    assert -3 <= integer_value <= 4
    import pytest
    for kwargs in ({"speed": float("nan")}, {"speed": float("inf")}, {"speed": -1}):
        with pytest.raises(ValueError):
            AnimationRule(integer_op.uid, "shift_r", -3, 4, **kwargs)
    with pytest.raises(ValueError):
        engine.evaluate_rule(AnimationRule(integer_op.uid, "shift_r", -900, 900),
                             4, 0.5, integer_spec)


def test_disabled_and_missing_instance_rules_are_ignored_and_persisted(tmp_path):
    from hexglitcher.io.recipe import load_project, save_project

    doc, op = _doc()
    disabled = AnimationRule(op.uid, "amount", 0, 255, speed=0.37,
                             enabled=False, uid="off")
    missing = AnimationRule("gone", "amount", 0, 255, speed=2.75, uid="orphan")
    doc.evolution_rules = [disabled, missing]
    before = op.params.copy()
    result = EvolutionEngine().evaluate_document(doc, EvolutionConfig(8, 2.0, rules=tuple(doc.evolution_rules)))
    assert result.layers[1].ops[0].params["amount"] == before["amount"]
    path = tmp_path / "rules.glitch"
    save_project(doc, str(path))
    restored = load_project(str(path))
    assert [rule.to_dict() for rule in restored.evolution_rules] == [
        rule.to_dict() for rule in doc.evolution_rules]
    assert restored.layers[1].ops[0].uid == op.uid


def test_legacy_glitch_without_operation_uids_or_evolution_rules_loads():
    doc, _op = _doc()
    data = doc.to_dict(embed_sources=True)
    data.pop("evolution_rules", None)
    for layer in data["layers"]:
        for operation in layer["ops"]:
            operation.pop("uid", None)
    restored = Document.from_dict(data)
    assert restored.evolution_rules == []
    assert restored.layers[1].ops[0].uid


def test_jpeg_quantization_factor_is_generically_animated():
    pixels = np.random.default_rng(7).integers(0, 256, size=(48, 48, 3), dtype=np.uint8)
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format="JPEG", quality=90)
    doc = Document.from_source(SourceImage(stream.getvalue(), ".jpg"))
    layer = doc.duplicate_layer(0)
    op = Operation("jpeg.quant_scale", {"factor": 2.0})
    layer.ops = [op]
    rule = AnimationRule(op.uid, "factor", 0.5, 6.0, speed=0.37,
                         behavior="ping-pong", curve="smooth")
    engine = EvolutionEngine()
    a = engine.evaluate_document(doc, EvolutionConfig(2, 0.0, rules=(rule,)))
    b = engine.evaluate_document(doc, EvolutionConfig(2, 0.8, rules=(rule,)))
    image_a, _ = RenderEngine().render(a)
    image_b, _ = RenderEngine().render(b)
    assert a.layers[1].ops[0].params["factor"] != b.layers[1].ops[0].params["factor"]
    assert not np.array_equal(image_a, image_b)
