"""Animation frame generation and streaming GIF export regression tests."""
import io
import gc
import weakref
from threading import Event

import numpy as np
import pytest
from PIL import Image

from hexglitcher.engine.animation import (
    FrameSequence, FrameSequenceConfig, GenerationCancelled,
)
from hexglitcher.engine.document import Document
from hexglitcher.engine.layer import SourceImage
from hexglitcher.engine.operation import Operation
from hexglitcher.engine.pipeline import RenderEngine
from hexglitcher.io.export import export_animation
from hexglitcher.ops import register_builtin_ops

register_builtin_ops()


def _document(seed=None):
    pixels = np.zeros((32, 32, 3), dtype=np.uint8)
    pixels[..., 0] = np.arange(32, dtype=np.uint8)[None, :] * 7
    pixels[..., 1] = np.arange(32, dtype=np.uint8)[:, None] * 7
    pixels[..., 2] = 90
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    doc = Document.from_source(SourceImage(data=stream.getvalue(), ext=".png"))
    glitch = doc.duplicate_layer(0)
    glitch.ops = [Operation("pixel.noise", {"amount": 55, "seed": seed})]
    return doc


def test_random_access_frame_is_reproducible_and_order_independent():
    doc = _document(seed=None)
    config = FrameSequenceConfig.from_options(frames=5, project_seed=17, max_dim=24)
    sequence = FrameSequence(doc, config)
    target_a = sequence.frame(3)
    sequence.frame(0)
    sequence.frame(4)
    target_b = sequence.frame(3)
    assert np.array_equal(target_a, target_b)


def test_project_seed_changes_frame_for_unseeded_random_op():
    doc = _document(seed=None)
    a = FrameSequence(doc, FrameSequenceConfig.from_options(4, project_seed=11)).frame(0)
    b = FrameSequence(doc, FrameSequenceConfig.from_options(4, project_seed=12)).frame(0)
    assert not np.array_equal(a, b)


def test_explicit_effect_seed_keeps_existing_still_render_behavior():
    doc = _document(seed=31)
    expected, _ = RenderEngine().render(doc.snapshot())
    sequence = FrameSequence(doc, FrameSequenceConfig.from_options(3, mode="static"))
    actual = sequence.frame(0)
    assert np.array_equal(expected, actual)
    assert np.array_equal(actual, sequence.frame(1))


def test_document_seed_participates_in_cache_key_for_implicit_random_seed():
    doc = _document(seed=None)
    engine = RenderEngine()
    first, _ = engine.render(doc)
    doc.seed += 1
    changed, _ = engine.render(doc)
    assert not np.array_equal(first, changed)


def test_gif_export_preserves_options_and_writes_valid_animation(tmp_path):
    destination = tmp_path / "test.gif"
    progress = []
    count = export_animation(
        _document(seed=5), str(destination), frames=4, fps=10,
        loop="pingpong", max_dim=24, dither=False,
        progress=lambda value, total: progress.append((value, total)),
    )
    assert count == 6
    assert progress[-1] == (10, 10)
    with Image.open(destination) as gif:
        assert gif.format == "GIF"
        assert gif.n_frames == 6
        assert gif.info["duration"] == 100
        assert gif.info["loop"] == 0
        gif.seek(5)
        assert gif.size == (24, 24)


def test_cancel_removes_temporary_files_and_preserves_existing_destination(tmp_path):
    destination = tmp_path / "already.gif"
    destination.write_bytes(b"keep this file")
    cancel = Event()

    def stop_after_first_frame(value, _total):
        if value == 1:
            cancel.set()

    with pytest.raises(GenerationCancelled):
        export_animation(_document(seed=4), str(destination), frames=5,
                         progress=stop_after_first_frame, cancel_event=cancel)
    assert destination.read_bytes() == b"keep this file"
    assert not list(tmp_path.glob(".hexglitcher-*.gif.tmp"))
    assert not list(tmp_path.glob("hexglitcher-gif-frames-*"))


def test_cancelled_before_start_creates_no_output(tmp_path):
    destination = tmp_path / "cancel.gif"
    event = Event()
    event.set()
    with pytest.raises(GenerationCancelled):
        export_animation(_document(seed=1), str(destination), frames=3,
                         cancel_event=event)
    assert not destination.exists()


def test_cancel_during_encoding_removes_partial_output(tmp_path):
    destination = tmp_path / "encoding-cancel.gif"
    cancel = Event()

    def stop_during_encoding(done, _total):
        if done == 4:  # first encoded frame completed
            cancel.set()

    with pytest.raises(GenerationCancelled):
        export_animation(_document(seed=8), str(destination), frames=3,
                         progress=stop_during_encoding, cancel_event=cancel)
    assert not destination.exists()
    assert not list(tmp_path.glob(".hexglitcher-*.gif.tmp"))
    assert not list(tmp_path.glob("hexglitcher-gif-frames-*"))


def test_frame_iterator_yields_one_frame_at_a_time():
    sequence = FrameSequence(_document(seed=3), FrameSequenceConfig(frames=6))
    iterator = sequence.iter_frames()
    index, frame = next(iterator)
    assert index == 0 and frame.shape == (32, 32, 4)
    del frame
    assert next(iterator)[0] == 1
    iterator.close()
    sequence.frame(5)
    assert not sequence._engine._cache


def test_gif_export_keeps_only_a_bounded_number_of_rendered_arrays(tmp_path, monkeypatch):
    import hexglitcher.io.export as export_module

    live_arrays = []
    maximum_live = 0

    def fake_iter_frames(self, cancel_event=None, progress=None):
        nonlocal maximum_live
        for index in range(self.config.frames):
            gc.collect()
            maximum_live = max(maximum_live, sum(ref() is not None for ref in live_arrays))
            rgba = np.full((256, 256, 4), index, dtype=np.uint8)
            live_arrays.append(weakref.ref(rgba))
            yield index, rgba

    monkeypatch.setattr(FrameSequence, "iter_frames", fake_iter_frames)
    destination = tmp_path / "stream.gif"
    export_module.export_animation(_document(seed=1), str(destination), frames=12,
                                   max_dim=256, dither=False)
    assert maximum_live <= 2
    with Image.open(destination) as gif:
        assert gif.n_frames == 12


def test_parameter_sweep_is_repeatable():
    doc = _document(seed=2)
    op = doc.layers[-1].ops[0]
    settings = FrameSequenceConfig.from_options(
        5, project_seed=2,
        sweep={"layer": 1, "op_uid": op.uid, "param": "amount", "start": 0, "end": 100},
    )
    sequence = FrameSequence(doc, settings)
    assert np.array_equal(sequence.frame(2), sequence.frame(2))
