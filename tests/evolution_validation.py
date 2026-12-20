"""Headless visual validation: synthetic source, frame PNGs, and contact sheets.

Run from the repository root with ``python tests/evolution_validation.py``.
Generated files go to tests/output/evolution_validation and are ignored by git.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hexglitcher.engine.document import Document
from hexglitcher.engine.animation import AnimationMode, FrameSequence, FrameSequenceConfig
from hexglitcher.engine.layer import SourceImage
from hexglitcher.engine.operation import Operation
from hexglitcher.engine.animation_rules import AnimationRule
from hexglitcher.engine.evolution import EvolutionEngine
from hexglitcher.engine.pipeline import RenderEngine
from hexglitcher.ops import register_builtin_ops


def synthetic_image(size: int = 256) -> np.ndarray:
    """Color grid with gradients, circles, diagonals, and fine detail."""
    y, x = np.mgrid[0:size, 0:size]
    tile = (x // 32 + y // 32) % 2
    rgb = np.empty((size, size, 3), dtype=np.uint8)
    rgb[..., 0] = (x * 255 // (size - 1) + tile * 50) % 256
    rgb[..., 1] = (y * 255 // (size - 1) + tile * 80) % 256
    rgb[..., 2] = ((x ^ y) + tile * 70) % 256
    image = Image.fromarray(rgb)
    draw = ImageDraw.Draw(image)
    for radius in range(18, size // 2, 26):
        draw.ellipse((size // 2 - radius, size // 2 - radius,
                      size // 2 + radius, size // 2 + radius), outline=(255, 255, 255), width=2)
    for pos in range(0, size, 12):
        draw.line((pos, 0, size - pos, size), fill=(20, 20, 20), width=1)
    return np.asarray(image)


def make_document(effect: str, mode: str = "static") -> tuple[Document, Operation]:
    stream = io.BytesIO()
    image = Image.fromarray(synthetic_image())
    image_format, extension = (("JPEG", ".jpg") if effect == "jpeg.quant_scale"
                               else ("PNG", ".png"))
    image.save(stream, format=image_format, quality=92)
    doc = Document.from_source(SourceImage(stream.getvalue(), extension, "synthetic-validation"))
    layer = doc.duplicate_layer(0)
    params = {
        "pixel.noise": {"amount": 70, "mono": False, "seed": 812},
        "pixel.channel_shift": {"shift_r": 12, "shift_g": -5, "shift_b": -12},
        "pixel.row_shift": {"axis": "rows", "mode": "random",
                            "max_shift": 22, "rate": 4.0, "seed": 812},
        "pixel.sort": {"direction": "horizontal", "by": "brightness", "low": 0.25,
                       "high": 0.8, "reverse": False},
        "decoder.wrong_width": {"width_delta": 8, "offset": 0, "channels": "3 (RGB)"},
        "decoder.planar": {"shift": 0},
        "jpeg.quant_scale": {"factor": 2.0},
    }[effect]
    op = Operation(effect, params)
    # Stable operation identity also fixes the engine RNG contract across runs.
    op.uid = hashlib.sha256(f"evolution-validation-{effect}".encode()).hexdigest()
    layer.ops = [op]
    engine = EvolutionEngine()
    rules = []
    for key in sorted(engine.supported_parameters(effect)):
        spec = op.optype.spec(key)
        center = float(op.params[key])
        span = (float(spec.animation_span) if spec.animation_span is not None
                else max((float(spec.max) - float(spec.min)) * 0.1, 0.1))
        rules.append(AnimationRule(
            op.uid, key, max(float(spec.min), center - span),
            min(float(spec.max), center + span), speed=1.0,
            behavior="random-smooth" if effect == "pixel.noise" else "ping-pong"))
    doc.evolution_rules = rules
    return doc, op


def save_contact_sheet(frames: list[Image.Image], path: Path, labels: list[str]) -> None:
    thumb_w, thumb_h = 256, 280
    sheet = Image.new("RGB", (thumb_w * len(frames), thumb_h), "#202020")
    draw = ImageDraw.Draw(sheet)
    for i, frame in enumerate(frames):
        sheet.paste(frame.convert("RGB").resize((thumb_w, 256)), (i * thumb_w, 0))
        draw.text((i * thumb_w + 6, 260), labels[i], fill="white")
    sheet.save(path)


def save_mode_contact_sheet(mode: str, effects: tuple[str, ...], output: Path,
                            frame_count: int) -> None:
    thumb_w, thumb_h, label_h = 256, 256, 24
    sheet = Image.new("RGB", (thumb_w * frame_count,
                              (thumb_h + label_h) * len(effects)), "#202020")
    draw = ImageDraw.Draw(sheet)
    labels = [f"t={i / ((frame_count - 1) / 4.0):.2f}s" for i in range(frame_count)]
    for row, effect in enumerate(effects):
        folder = output / effect.replace(".", "_") / mode
        top = row * (thumb_h + label_h)
        draw.text((6, top + 5), effect, fill="white")
        for index, timestamp in enumerate(labels):
            path = folder / f"frame_{index:03d}.png"
            with Image.open(path) as frame:
                sheet.paste(frame.convert("RGB").resize((thumb_w, thumb_h)),
                            (index * thumb_w, top + label_h))
            draw.text((index * thumb_w + 6, top + label_h + thumb_h - 15),
                      timestamp, fill="white", stroke_width=1, stroke_fill="#202020")
    sheet.save(output / f"contact_sheet_{mode}.png")


def main() -> None:
    register_builtin_ops()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "tests/output/evolution_validation")
    parser.add_argument("--frames", type=int, default=7)
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args()
    if args.frames < 2 or args.speed < 0:
        parser.error("--frames must be >= 2 and --speed must be >= 0")
    args.output.mkdir(parents=True, exist_ok=True)
    fps = (args.frames - 1) / 4.0
    effects = ("pixel.noise", "pixel.channel_shift", "pixel.row_shift", "pixel.sort",
               "decoder.wrong_width", "decoder.planar", "jpeg.quant_scale")
    for effect in effects:
        for mode in ("static", "random", "evolution"):
            doc, _op = make_document(effect, mode)
            effect_dir = args.output / effect.replace(".", "_") / mode
            effect_dir.mkdir(parents=True, exist_ok=True)
            config = FrameSequenceConfig(
                frames=args.frames, project_seed=812, mode=AnimationMode(mode),
                fps=fps)
            if mode == "evolution":
                doc.evolution_rules = [replace(rule, speed=args.speed)
                                       for rule in doc.evolution_rules]
            sequence = FrameSequence(doc, config, RenderEngine(max_cache=0))
            rendered: list[Image.Image] = []
            timings = []
            rgba_frames = []
            for index in range(args.frames):
                start = time.perf_counter()
                rgba = sequence.frame(index)
                timings.append(time.perf_counter() - start)
                rgba_frames.append(rgba)
                frame = Image.fromarray(rgba)
                frame.save(effect_dir / f"frame_{index:03d}.png")
                rendered.append(frame)
            labels = [f"t={i / fps:.2f}s" for i in range(args.frames)]
            save_contact_sheet(rendered, effect_dir / "contact_sheet.png", labels)
            ms = np.asarray(timings) * 1000
            arrays = [rgba.astype(np.int16) for rgba in rgba_frames]
            adjacent_mae = [float(np.mean(np.abs(a - b))) for a, b in zip(arrays, arrays[1:])]
            unique = len({hashlib.blake2b(frame.tobytes(), digest_size=16).digest()
                          for frame in rgba_frames})
            reverse = FrameSequence(doc, config, RenderEngine(max_cache=0))
            order_matches = all(
                np.array_equal(rgba_frames[index], reverse.frame(index))
                for index in reversed(range(args.frames)))
            print(f"{effect}/{mode}: {len(rendered)} frames; mean={ms.mean():.1f} ms, "
                  f"median={np.median(ms):.1f} ms; unique={unique}; "
                  f"adjacent MAE mean/max={np.mean(adjacent_mae):.2f}/"
                  f"{max(adjacent_mae, default=0.0):.2f}; reverse-order deterministic="
                  f"{order_matches}; {effect_dir}")
    for mode in ("static", "random", "evolution"):
        save_mode_contact_sheet(mode, effects, args.output, args.frames)

    # Equal effective times must reach the same seeded trajectory at each speed.
    for effect in effects:
        doc, _op = make_document(effect)
        samples = []
        for speed, index in ((0.25, 16), (0.5, 8), (1.0, 4), (2.0, 2)):
            doc.evolution_rules = [replace(rule, speed=speed)
                                   for rule in doc.evolution_rules]
            config = FrameSequenceConfig(frames=17, project_seed=812,
                                         mode=AnimationMode.EVOLUTION, fps=8,
                                         evolution_speed=1.0)
            samples.append(FrameSequence(doc, config).frame(index))
        consistent = all(np.array_equal(samples[0], frame) for frame in samples[1:])
        print(f"{effect}/speed trajectory equality at 0.25, 0.5, 1, 2: {consistent}")


if __name__ == "__main__":
    main()
