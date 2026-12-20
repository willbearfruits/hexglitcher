"""Export a rendered document to an image file (full resolution)."""
from __future__ import annotations

import os
import tempfile
from typing import Optional
from threading import Event

import numpy as np
from PIL import GifImagePlugin, Image

from ..engine.document import Document
from ..engine.pipeline import RenderEngine
from ..engine.animation import (AnimationMode, FrameSequence, FrameSequenceConfig,
                                GenerationCancelled)

try:
    import cv2  # type: ignore
except Exception:  # pragma: no cover
    cv2 = None


def render_full(doc: Document) -> Optional[np.ndarray]:
    """Render the whole document at native resolution -> RGBA uint8 (or None)."""
    rgba, _ok = RenderEngine().render(doc.snapshot(), max_dim=None)
    return rgba


def export_document(doc: Document, path: str, quality: int = 92) -> None:
    rgba = render_full(doc)
    if rgba is None:
        raise RuntimeError("Nothing to export (no decodable image).")
    im = Image.fromarray(rgba)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".jpg", ".jpeg", ".bmp"):
        im = im.convert("RGB")
        im.save(path, quality=quality)
    else:
        im.save(path)


def _apply_sweep(doc: Document, sweep: dict, t: float) -> None:
    """Set the swept op parameter to its interpolated value at position t in [0,1]."""
    try:
        layer = doc.layers[sweep["layer"]]
    except (IndexError, KeyError, TypeError):
        return
    value = sweep["start"] + (sweep["end"] - sweep["start"]) * t
    for op in layer.ops:
        if op.uid == sweep.get("op_uid"):
            spec = op.optype.spec(sweep["param"])
            op.params[sweep["param"]] = (
                int(round(value)) if (spec and spec.kind in ("int", "seed")) else float(value)
            )
            return


def _shared_palette(frames_rgb, colors: int = 256):
    """One adaptive palette derived from a thumbnail montage of every frame.

    Mapping all frames to a single palette is what kills the per-frame colour
    flicker that plagues naive frame-by-frame GIF quantization.
    """
    thumbs = []
    for im in frames_rgb:
        t = im.copy()
        t.thumbnail((144, 144))
        thumbs.append(t)
    w = max(t.width for t in thumbs)
    montage = Image.new("RGB", (w, sum(t.height for t in thumbs)))
    y = 0
    for t in thumbs:
        montage.paste(t, (0, y))
        y += t.height
    return montage.convert("P", palette=Image.Palette.ADAPTIVE, colors=colors)


def export_animation(doc: Document, path: str, frames: int = 24, fps: float = 12,
                     loop: str = "forever", max_dim: Optional[int] = None,
                     sweep: Optional[dict] = None, dither: bool = True,
                     progress=None, cancel_event: Optional[Event] = None,
                     mode: AnimationMode | str = AnimationMode.RANDOM,
                     project_seed: Optional[int] = None,
                     evolution_speed: float = 1.0) -> int:
    """Render an animated GIF from the current stack.

    Without `sweep`, the document **seed** is swept (random-ish variation). With a
    `sweep` dict ``{layer, op_uid, param, start, end}``, that op parameter is
    interpolated start->end across the frames for smooth, intentional motion.
    `loop` is ``"forever" | "once" | "pingpong"``; `max_dim` downscales for a
    smaller file. All frames share one adaptive palette (optionally dithered) so
    colours stay stable. Full-size intermediates are spooled to disk and GIF
    frames are encoded sequentially. `progress(done, total)` spans rendering and
    encoding. `cancel_event` may be set between frames to abort safely; the
    destination is replaced only after a complete GIF is ready. Returns frames written.
    """
    n = max(2, int(frames))
    if not (100 / 65535) <= float(fps) <= 50:
        raise ValueError("GIF supports frame rates from about 0.002 to 50 FPS.")
    seed = doc.seed if project_seed is None else int(project_seed)
    config = FrameSequenceConfig.from_options(
        n, seed, max_dim, sweep, mode=mode, fps=fps,
        evolution_speed=evolution_speed)
    sequence = FrameSequence(doc, config)
    palette_sample_count = min(n, 64)
    palette_indices = {
        round(i * (n - 1) / max(1, palette_sample_count - 1))
        for i in range(palette_sample_count)
    }
    destination = os.path.abspath(path)
    parent = os.path.dirname(destination) or os.curdir
    temp_output = None
    try:
        # Rendered full-size frames live on disk; RAM holds only a bounded-size
        # thumbnail set for the shared palette and the one frame being encoded.
        with tempfile.TemporaryDirectory(prefix="hexglitcher-gif-frames-") as spool:
            thumbs = []
            for index, rgba in sequence.iter_frames(cancel_event):
                if cancel_event is not None and cancel_event.is_set():
                    raise GenerationCancelled("GIF export cancelled")
                image = Image.fromarray(rgba).convert("RGB")
                frame_path = os.path.join(spool, f"{index:06d}.png")
                image.save(frame_path, format="PNG")
                if index in palette_indices:
                    thumb = image.copy()
                    thumb.thumbnail((144, 144))
                    thumbs.append(thumb)
                del image, rgba
                if progress:
                    progress(index + 1, n + n + (n - 2 if loop == "pingpong" else 0))

            if not thumbs:
                raise RuntimeError("Nothing to export (no decodable image).")
            palette = _shared_palette(thumbs)
            del thumbs
            palette_bytes = bytes((palette.getpalette() or [])[:768]).ljust(768, b"\0")
            with Image.open(os.path.join(spool, "000000.png")) as first:
                gif_size = first.size
            count = n + (max(0, n - 2) if loop == "pingpong" else 0)
            total_work = n + count
            fd, temp_output = tempfile.mkstemp(prefix=".hexglitcher-", suffix=".gif.tmp", dir=parent)
            os.close(fd)
            duration_cs = max(2, int(round(100 / max(1, int(fps)))))
            with open(temp_output, "wb") as out:
                header_image = Image.new("P", gif_size)
                header_image.putpalette(list(palette_bytes))
                header_options = {} if loop == "once" else {"loop": 0}
                for chunk in GifImagePlugin._get_global_header(header_image, header_options):
                    out.write(chunk)
                dither_mode = Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE
                def frame_order():
                    yield from range(n)
                    if loop == "pingpong" and n > 2:
                        yield from range(n - 2, 0, -1)

                for written, index in enumerate(frame_order(), 1):
                    if cancel_event is not None and cancel_event.is_set():
                        raise GenerationCancelled("GIF export cancelled")
                    with Image.open(os.path.join(spool, f"{index:06d}.png")) as frame:
                        quant = frame.convert("RGB").quantize(palette=palette, dither=dither_mode)
                        if written == 1:
                            width, height = quant.size
                        elif quant.size != (width, height):
                            raise RuntimeError("Animation frames have inconsistent dimensions")
                        GifImagePlugin._write_frame_data(
                            out, quant, (0, 0),
                            {"duration": duration_cs * 10, "disposal": 2},
                        )
                    del quant
                    if progress:
                        progress(n + written, total_work)
                out.write(b";\x00")
                out.flush()
                os.fsync(out.fileno())
            if cancel_event is not None and cancel_event.is_set():
                raise GenerationCancelled("GIF export cancelled")
            os.replace(temp_output, destination)
            temp_output = None
            return count
    finally:
        if temp_output and os.path.exists(temp_output):
            os.remove(temp_output)


def video_encoder() -> str:
    """Compatibility wrapper for the runtime-probed video encoder selector."""
    from .animation_export import video_encoder as _video_encoder
    return _video_encoder()


def export_png_sequence(*args, **kwargs) -> int:
    """Compatibility re-export of the shared-generator PNG sequence exporter."""
    from .animation_export import export_png_sequence as _export
    return _export(*args, **kwargs)


def export_animation_mp4(*args, **kwargs) -> int:
    """Compatibility re-export of the shared-generator MP4 exporter."""
    from .animation_export import export_animation_mp4 as _export
    return _export(*args, **kwargs)


def available_video_codecs() -> tuple[str, ...]:
    from .animation_export import available_video_codecs as _available
    return _available()


def export_video(doc: Document, path: str, fps: Optional[float] = None,
                 frames: Optional[int] = None, audio_from: Optional[str] = None,
                 progress=None, cancel_event: Optional[Event] = None,
                 codec: Optional[str] = None, quality: int = 20) -> int:
    """Compatibility re-export of the safe, cancellable full-video exporter."""
    from .animation_export import export_video as _export
    return _export(doc, path, fps, frames, audio_from, progress,
                   cancel_event, codec, quality)
