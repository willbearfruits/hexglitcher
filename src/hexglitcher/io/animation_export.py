"""Streaming animation exporters built on the shared FrameSequence API."""
from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
import tempfile
from fractions import Fraction
from threading import Event
from typing import Optional

import numpy as np
from PIL import Image

from ..engine.animation import (
    AnimationMode, FrameSequence, FrameSequenceConfig, GenerationCancelled,
)
from ..engine.document import Document
from ..engine.pipeline import RenderEngine
from ..engine.video import SourceVideo
from .binary_resolver import ffmpeg_path, ffprobe_path

_ENCODER_CACHE: Optional[tuple[str, ...]] = None
_ENCODER_CANDIDATES = (
    "libx264", "libx265", "mpeg4", "h264_nvenc", "hevc_nvenc",
    "h264_qsv", "hevc_qsv", "h264_amf",
)


def _ffmpeg() -> str:
    try:
        return ffmpeg_path()
    except FileNotFoundError as exc:
        raise RuntimeError(str(exc)) from exc


def _ffprobe() -> str:
    try:
        return ffprobe_path()
    except FileNotFoundError as exc:
        raise RuntimeError(str(exc)) from exc


def _encoder_works(encoder: str) -> bool:
    """Probe actual runtime usability; hardware encoders must have a working device."""
    try:
        command = [
            _ffmpeg(), "-hide_banner", "-loglevel", "error", "-f", "rawvideo",
            "-pix_fmt", "rgba", "-s", "64x64", "-r", "1", "-i", "pipe:0",
            "-frames:v", "1", "-c:v", encoder, "-pix_fmt", "yuv444p", "-f", "null", "-",
        ]
        result = subprocess.run(
            command, input=bytes(64 * 64 * 4), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=3, check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def available_video_codecs(runtime_check: bool = True) -> tuple[str, ...]:
    """List installed codecs, optionally probing runtime/device usability.

    The settings dialog asks for the fast installed list. The export worker
    probes the selected encoder and falls back to a usable software encoder.
    """
    global _ENCODER_CACHE
    if runtime_check and _ENCODER_CACHE is not None:
        return _ENCODER_CACHE
    try:
        _ffmpeg()
        _ffprobe()
    except RuntimeError:
        if runtime_check:
            _ENCODER_CACHE = ()
        return ()
    try:
        result = subprocess.run([_ffmpeg(), "-hide_banner", "-encoders"],
                                capture_output=True, text=True, timeout=15, check=False)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        if runtime_check:
            _ENCODER_CACHE = ()
        return ()
    listed = set(re.findall(r"\s([A-Za-z0-9_]+)\s+", result.stdout))
    candidates = [name for name in _ENCODER_CANDIDATES if name in listed]
    if not runtime_check:
        return tuple(candidates)
    _ENCODER_CACHE = tuple(name for name in candidates if _encoder_works(name))
    return _ENCODER_CACHE


def video_encoder(preferred: Optional[str] = None) -> str:
    """Use a selected usable encoder or fall back to software H.264/MPEG-4."""
    installed = available_video_codecs(runtime_check=False)
    if preferred and preferred in installed and _encoder_works(preferred):
        return preferred
    # Prefer H.264 software; if the user's selected encoder or H.264 is not
    # functional, try other software encoders before any hardware backend.
    for fallback in ("libx264", "mpeg4", "libx265"):
        if fallback in installed and fallback != preferred and _encoder_works(fallback):
            return fallback
    for candidate in installed:
        if candidate != preferred and _encoder_works(candidate):
            return candidate
    if preferred:
        raise RuntimeError(f"Selected encoder {preferred!r} failed its runtime test, and no fallback works.")
    raise RuntimeError("FFmpeg has no usable MP4 video encoder.")


def _report(progress, done: int, total: int) -> None:
    if progress is not None:
        progress(int(done), int(total))


def export_png_sequence(doc: Document, directory: str, frames: int = 24,
                        fps: float = 12, mode: AnimationMode | str = AnimationMode.RANDOM,
                        project_seed: Optional[int] = None, evolution_speed: float = 1.0,
                        max_dim: Optional[int] = None, sweep: Optional[dict] = None,
                        metadata: bool = True, progress=None,
                        cancel_event: Optional[Event] = None) -> int:
    """Stream PNGs into a staging directory and publish only a complete sequence.

    Existing non-empty destinations are rejected. Cancellation or write failure
    removes the staging directory and cannot leave a folder that looks complete.
    """
    n = max(2, int(frames))
    seed = doc.seed if project_seed is None else int(project_seed)
    config = FrameSequenceConfig.from_options(
        n, seed, max_dim, sweep, mode=mode, fps=fps,
        evolution_speed=evolution_speed)
    sequence = FrameSequence(doc.snapshot(), config)
    destination = os.path.abspath(directory)
    parent = os.path.dirname(destination) or os.curdir
    os.makedirs(parent, exist_ok=True)
    if os.path.exists(destination) and os.listdir(destination):
        raise FileExistsError(f"PNG sequence destination is not empty: {destination}")
    digits = max(4, len(str(n)))
    staging = tempfile.mkdtemp(prefix=".hexglitcher-png-", dir=parent)
    width = height = 0
    try:
        for index, rgba in sequence.iter_frames(cancel_event):
            if cancel_event is not None and cancel_event.is_set():
                raise GenerationCancelled("PNG sequence export cancelled")
            height, width = rgba.shape[:2]
            image = Image.fromarray(rgba, mode="RGBA")
            name = f"frame_{index + 1:0{digits}d}.png"
            try:
                image.save(os.path.join(staging, name), format="PNG")
            except OSError as exc:
                if exc.errno == errno.ENOSPC:
                    raise RuntimeError("Insufficient disk space while writing the PNG sequence.") from exc
                raise
            finally:
                image.close()
                del rgba
            _report(progress, index + 1, n)
        if metadata:
            payload = {
                "fps": float(fps), "frame_count": n,
                "mode": AnimationMode(mode).value, "base_seed": seed,
                "evolution_speed": float(evolution_speed),
                "evolution_rules": [rule.to_dict() for rule in doc.evolution_rules],
                "width": width, "height": height,
            }
            with open(os.path.join(staging, "animation.json"), "w", encoding="utf-8") as out:
                json.dump(payload, out, indent=2)
                out.write("\n")
        if cancel_event is not None and cancel_event.is_set():
            raise GenerationCancelled("PNG sequence export cancelled")
        if os.path.exists(destination):
            os.rmdir(destination)  # Existing non-empty destinations were rejected above.
        os.replace(staging, destination)
        staging = ""
        return n
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise RuntimeError("Insufficient disk space while writing the PNG sequence.") from exc
        raise
    finally:
        if staging and os.path.exists(staging):
            shutil.rmtree(staging, ignore_errors=True)


def _verify_mp4(path: str, expected_frames: int, expected_size: tuple[int, int],
                expected_fps: float, expect_audio: bool = False) -> dict:
    result = subprocess.run(
        [_ffprobe(), "-v", "error", "-count_frames", "-show_streams",
         "-show_format", "-of", "json", path],
        capture_output=True, text=True, timeout=120, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"FFprobe could not verify the MP4: {result.stderr[-500:]}")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("FFprobe returned invalid MP4 metadata.") from exc
    video = next((stream for stream in data.get("streams", [])
                  if stream.get("codec_type") == "video"), None)
    if video is None:
        raise RuntimeError("MP4 output contains no video stream.")
    if (int(video.get("width", 0)), int(video.get("height", 0))) != expected_size:
        raise RuntimeError("MP4 output dimensions do not match the requested resolution.")
    try:
        actual_fps = float(Fraction(video.get("avg_frame_rate", "0/1")))
    except (ValueError, ZeroDivisionError):
        actual_fps = 0.0
    if not actual_fps or abs(actual_fps - float(expected_fps)) > 0.01:
        raise RuntimeError(f"MP4 frame rate is {actual_fps:g}; expected {expected_fps:g} FPS.")
    try:
        actual_frames = int(video.get("nb_read_frames", "-1"))
    except (TypeError, ValueError):
        actual_frames = -1
    if actual_frames != expected_frames:
        raise RuntimeError(f"MP4 contains {actual_frames} frames; expected {expected_frames}.")
    if expect_audio and not any(stream.get("codec_type") == "audio"
                                for stream in data.get("streams", [])):
        raise RuntimeError("The source had audio, but FFprobe found no audio in the output.")
    return data


def _source_has_audio(path: str) -> bool:
    result = subprocess.run(
        [_ffprobe(), "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=codec_type", "-of", "csv=p=0", path],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"FFprobe could not inspect source audio: {result.stderr[-500:]}")
    return bool(result.stdout.strip())


def _quality_args(codec: str, quality: int) -> list[str]:
    quality = max(0, min(51, int(quality)))
    if codec in ("libx264", "libx265"):
        return ["-crf", str(quality)]
    if codec == "mpeg4":
        return ["-q:v", str(max(1, min(31, round(quality * 31 / 51))))]
    return []


def _encode_frames(doc: Document, output: str, config: FrameSequenceConfig,
                   codec: str, quality: int, audio_from: Optional[str],
                   progress, cancel_event: Optional[Event]) -> int:
    sequence = FrameSequence(doc.snapshot(), config)
    first_frame = sequence.frame(0, cancel_event)
    height, width = first_frame.shape[:2]
    if width <= 0 or height <= 0:
        raise RuntimeError("Nothing to export.")
    command = [
        _ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
        "-pix_fmt", "rgba", "-s", f"{width}x{height}", "-r", str(config.fps),
        "-i", "pipe:0",
    ]
    expect_audio = False
    if audio_from:
        expect_audio = _source_has_audio(audio_from)
        command += ["-i", audio_from]
    command += ["-map", "0:v:0"]
    if audio_from:
        command += ["-map", "1:a:0?", "-c:a", "copy"]
    command += ["-c:v", codec] + _quality_args(codec, quality)
    command += ["-pix_fmt", "yuv444p", "-frames:v", str(config.frames),
                "-movflags", "+faststart", output]
    written = 0
    with tempfile.TemporaryFile() as errfile:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=errfile)
        try:
            for index in range(config.frames):
                if cancel_event is not None and cancel_event.is_set():
                    raise GenerationCancelled("MP4 export cancelled")
                rgba = first_frame if index == 0 else sequence.frame(index, cancel_event)
                if rgba.shape[:2] != (height, width):
                    raise RuntimeError("Animation frames have inconsistent dimensions.")
                proc.stdin.write(np.ascontiguousarray(rgba).tobytes())
                written += 1
                del rgba
                _report(progress, written, config.frames)
            proc.stdin.close()
            try:
                return_code = proc.wait(timeout=120)
            except subprocess.TimeoutExpired as exc:
                proc.kill()
                proc.wait()
                raise RuntimeError("FFmpeg timed out while finalizing the MP4.") from exc
            if return_code != 0:
                errfile.seek(0)
                raise RuntimeError(f"FFmpeg ({codec}) failed: "
                                   f"{errfile.read().decode('utf-8', 'ignore')[-1000:]}")
        except BaseException:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            raise
    _verify_mp4(output, written, (width, height), config.fps, expect_audio)
    return written


def export_animation_mp4(doc: Document, path: str, frames: int = 24, fps: int = 24,
                         mode: AnimationMode | str = AnimationMode.RANDOM,
                         project_seed: Optional[int] = None, evolution_speed: float = 1.0,
                         max_dim: Optional[int] = None, sweep: Optional[dict] = None,
                         codec: Optional[str] = None, quality: int = 20,
                         audio_from: Optional[str] = None, progress=None,
                         cancel_event: Optional[Event] = None) -> int:
    """Render shared deterministic frames and stream them to FFmpeg."""
    if cancel_event is not None and cancel_event.is_set():
        raise GenerationCancelled("MP4 export cancelled")
    n = max(2, int(frames))
    seed = doc.seed if project_seed is None else int(project_seed)
    config = FrameSequenceConfig.from_options(
        n, seed, max_dim, sweep, mode=mode, fps=fps,
        evolution_speed=evolution_speed)
    encoder = video_encoder(codec)
    destination = os.path.abspath(path)
    parent = os.path.dirname(destination) or os.curdir
    os.makedirs(parent, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".hexglitcher-", suffix=".mp4", dir=parent)
    os.close(fd)
    try:
        count = _encode_frames(doc.snapshot(), temporary, config, encoder, quality,
                               audio_from, progress, cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise GenerationCancelled("MP4 export cancelled")
        os.replace(temporary, destination)
        temporary = ""
        return count
    finally:
        if temporary and os.path.exists(temporary):
            os.remove(temporary)


def export_video(doc: Document, path: str, fps: Optional[float] = None,
                 frames: Optional[int] = None, audio_from: Optional[str] = None,
                 progress=None, cancel_event: Optional[Event] = None,
                 codec: Optional[str] = None, quality: int = 20) -> int:
    """Export all input-video frames through the shared deterministic generator."""
    source = next((src for src in doc.sources.values() if isinstance(src, SourceVideo)), None)
    if source is None:
        raise ValueError("This export action requires a video source.")
    return export_animation_mp4(
        doc, path, frames=frames if frames is not None else source.frame_count,
        fps=fps if fps is not None else source.fps,
        mode=AnimationMode.STATIC, project_seed=doc.seed, evolution_speed=1.0,
        codec=codec, quality=quality, audio_from=audio_from or source.path,
        progress=progress, cancel_event=cancel_event,
    )
