"""Streaming animation format and preview/export consistency tests."""
import gc
import io
import json
import os
import shutil
import subprocess
import weakref
import wave
from threading import Event

import numpy as np
import pytest
from PIL import Image

from hexglitcher.engine.animation import (
    AnimationMode, DiskPreviewSequenceCache, FrameSequence, FrameSequenceConfig,
    GenerationCancelled, sequence_cache_key,
)
from hexglitcher.engine.document import Document
from hexglitcher.engine.animation_rules import AnimationRule
from hexglitcher.engine.layer import SourceImage
from hexglitcher.engine.operation import Operation
from hexglitcher.io.animation_export import (
    available_video_codecs, export_animation_mp4, export_png_sequence,
    export_video,
)
from hexglitcher.io.export import export_animation
from hexglitcher.ops import register_builtin_ops

register_builtin_ops()


def _document(with_noise=True):
    y, x = np.mgrid[:16, :16]
    pixels = np.stack((x * 10, y * 10, (x + y) * 5), axis=-1).astype(np.uint8)
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    doc = Document.from_source(SourceImage(stream.getvalue(), ".png"))
    if with_noise:
        layer = doc.duplicate_layer(0)
        op = Operation("pixel.noise", {"amount": 40, "seed": None})
        layer.ops = [op]
        doc.evolution_rules = [AnimationRule(op.uid, "amount", 10, 100,
                                             speed=1.3, behavior="random-smooth")]
    return doc


@pytest.mark.parametrize("mode", [AnimationMode.STATIC, AnimationMode.RANDOM,
                                    AnimationMode.EVOLUTION])
def test_png_sequence_matches_shared_frame_sequence(mode, tmp_path):
    doc = _document()
    config = FrameSequenceConfig(frames=7, project_seed=81, max_dim=12,
                                 mode=mode, fps=12.5, evolution_speed=1.3)
    expected = FrameSequence(doc, config)
    directory = tmp_path / f"{mode.value}_frames"
    progress = []
    count = export_png_sequence(
        doc, str(directory), frames=config.frames, fps=config.fps, mode=mode,
        project_seed=config.project_seed, evolution_speed=config.evolution_speed,
        max_dim=config.max_dim, progress=lambda done, total: progress.append((done, total)),
    )
    assert count == config.frames
    assert progress[-1] == (7, 7)
    for index in (0, 3, 6):
        with Image.open(directory / f"frame_{index + 1:04d}.png") as png:
            assert np.array_equal(np.asarray(png), expected.frame(index))
    metadata = json.loads((directory / "animation.json").read_text(encoding="utf-8"))
    assert metadata == {
        "fps": 12.5, "frame_count": 7, "mode": mode.value,
        "base_seed": 81, "evolution_speed": 1.3, "width": 12, "height": 12,
        "evolution_rules": [rule.to_dict() for rule in doc.evolution_rules],
    }


@pytest.mark.parametrize("mode", [AnimationMode.STATIC, AnimationMode.RANDOM,
                                    AnimationMode.EVOLUTION])
def test_disk_preview_frames_match_png_export_pixels(mode, tmp_path):
    doc = _document()
    config = FrameSequenceConfig(frames=5, project_seed=72, max_dim=12,
                                 mode=mode, fps=10, evolution_speed=0.7)
    cache = DiskPreviewSequenceCache(sequence_cache_key(doc, config), config.frames,
                                     parent_dir=str(tmp_path))
    sequence = FrameSequence(doc, config)
    for index, rgba in sequence.iter_frames():
        cache.put(index, rgba, sequence.last_decoded_ok)
    cache.mark_ready()
    folder = tmp_path / "exported"
    export_png_sequence(doc, str(folder), frames=config.frames, fps=config.fps,
                        mode=config.mode, project_seed=config.project_seed,
                        evolution_speed=config.evolution_speed, max_dim=config.max_dim)
    for index in range(config.frames):
        cached, _ok = cache.get(index)
        with Image.open(folder / f"frame_{index + 1:04d}.png") as png:
            assert np.array_equal(cached, np.asarray(png))
    cache.cleanup()


def test_png_sequence_1003_frames_has_adaptive_names_and_bounded_arrays(tmp_path, monkeypatch):
    live = []
    max_live = 0

    def fake_frame(_sequence, index, cancel_event=None):
        nonlocal max_live
        gc.collect()
        max_live = max(max_live, sum(ref() is not None for ref in live))
        frame = np.full((2, 2, 4), index % 256, dtype=np.uint8)
        live.append(weakref.ref(frame))
        return frame

    monkeypatch.setattr(FrameSequence, "frame", fake_frame)
    destination = tmp_path / "sequence"
    assert export_png_sequence(_document(False), str(destination), frames=1003,
                               mode=AnimationMode.STATIC, metadata=True) == 1003
    assert (destination / "frame_0001.png").exists()
    assert (destination / "frame_1003.png").exists()
    assert len(list(destination.glob("frame_*.png"))) == 1003
    assert json.loads((destination / "animation.json").read_text())[
        "frame_count"] == 1003
    assert max_live <= 2


def test_png_sequence_cancel_removes_staging_and_keeps_destination_absent(tmp_path):
    destination = tmp_path / "cancelled_sequence"
    cancel = Event()

    def stop_after_frame(done, _total):
        if done == 1:
            cancel.set()

    with pytest.raises(GenerationCancelled):
        export_png_sequence(_document(), str(destination), frames=10,
                            progress=stop_after_frame, cancel_event=cancel)
    assert not destination.exists()
    assert not list(tmp_path.glob(".hexglitcher-png-*"))


def test_png_sequence_rejects_nonempty_destination_without_overwriting(tmp_path):
    destination = tmp_path / "existing"
    destination.mkdir()
    marker = destination / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        export_png_sequence(_document(False), str(destination), frames=2)
    assert marker.read_text(encoding="utf-8") == "keep"


def test_gif_over_1000_frames_is_complete_and_decodable(tmp_path):
    path = tmp_path / "long.gif"
    count = export_animation(_document(False), str(path), frames=1001, fps=10,
                             mode=AnimationMode.STATIC, loop="once", dither=False)
    assert count == 1001
    with Image.open(path) as gif:
        assert gif.format == "GIF"
        assert gif.n_frames == 1001
        assert "loop" not in gif.info  # play-once has no Netscape loop extension
        gif.seek(1000)
        assert gif.size == (16, 16)


def test_animation_mp4_streams_and_ffprobe_verifies_metadata(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg/FFprobe are not on PATH")
    codecs = available_video_codecs()
    if not codecs:
        pytest.skip("No FFmpeg encoder passed the runtime probe")
    path = tmp_path / "animation.mp4"
    progress = []
    assert export_animation_mp4(
        _document(), str(path), frames=5, fps=12.5, mode=AnimationMode.EVOLUTION,
        project_seed=45, evolution_speed=1.2, codec=codecs[0], quality=24,
        progress=lambda done, total: progress.append((done, total)),
    ) == 5
    assert progress[-1] == (5, 5)
    info = subprocess.run(
        [shutil.which("ffprobe"), "-v", "error", "-count_frames", "-show_streams",
         "-of", "json", str(path)], capture_output=True, text=True, check=True,
    )
    stream = json.loads(info.stdout)["streams"][0]
    assert stream["codec_type"] == "video"
    assert int(stream["width"]) == 16 and int(stream["height"]) == 16
    assert int(stream["nb_read_frames"]) == 5
    assert abs(float(stream["avg_frame_rate"].split("/")[0]) /
               float(stream["avg_frame_rate"].split("/")[1]) - 12.5) < 0.01


def test_source_video_export_copies_audio_stream(tmp_path):
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe or "mpeg4" not in available_video_codecs():
        pytest.skip("FFmpeg/FFprobe with a working MPEG-4 encoder are required")
    audio = tmp_path / "audio.wav"
    with wave.open(str(audio), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(bytes(8000 * 2))
    source = tmp_path / "source.mp4"
    raw_frames = bytes((i * 17) % 256 for i in range(5 * 16 * 16 * 3))
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
         "-pix_fmt", "rgb24", "-s", "16x16", "-r", "5", "-i", "pipe:0",
         "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0", "-frames:v", "5",
         "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(source)],
        input=raw_frames, check=True, capture_output=True,
    )
    from hexglitcher.engine.video import SourceVideo
    doc = Document.from_video(SourceVideo.from_file(str(source)))
    output = tmp_path / "with_audio.mp4"
    assert export_video(doc, str(output), codec="mpeg4") == 5
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "stream=codec_type,codec_name",
         "-of", "json", str(output)], capture_output=True, text=True, check=True,
    )
    streams = json.loads(result.stdout)["streams"]
    assert any(stream["codec_type"] == "audio" and stream["codec_name"] == "aac"
               for stream in streams)
    assert any(stream["codec_type"] == "video" for stream in streams)
