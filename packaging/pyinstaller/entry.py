"""PyInstaller entry point for the standalone Windows/macOS/Linux build."""
from __future__ import annotations

import sys

from hexglitcher.app import main


def _sha256(path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run_self_test(output_dir: str) -> int:
    """Non-interactive verification of the frozen bundle and export pipeline.

    The packaged application is windowed, so this mode writes its report to
    ``<output_dir>/self-test.json`` instead of relying on console output.
    """
    import io
    import json
    import os
    import shutil
    import subprocess
    import traceback
    from pathlib import Path

    import numpy as np
    from PIL import Image

    from hexglitcher.engine.document import Document
    from hexglitcher.engine.layer import SourceImage
    from hexglitcher.io import binary_resolver
    from hexglitcher.io.animation_export import (
        available_video_codecs,
        export_animation_mp4,
        export_png_sequence,
    )
    from hexglitcher.io.export import export_animation
    from hexglitcher.ops import register_builtin_ops

    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "ok": False,
        "frozen": bool(getattr(sys, "frozen", False)),
        "executable": sys.executable,
        "meipass": getattr(sys, "_MEIPASS", None),
        "path_ffmpeg": shutil.which("ffmpeg"),
        "path_ffprobe": shutil.which("ffprobe"),
        "environment_overrides": {
            name: os.environ.get(name)
            for name in ("HEXGLITCHER_FFMPEG", "HEXGLITCHER_FFPROBE")
        },
        "tests": {},
    }
    try:
        if not report["frozen"] or not report["meipass"]:
            raise RuntimeError("self-test must run from a frozen PyInstaller bundle")
        runtime_root = Path(report["meipass"]).resolve()
        ffmpeg = Path(binary_resolver.ffmpeg_path()).resolve()
        ffprobe = Path(binary_resolver.ffprobe_path()).resolve()
        report["resolved"] = {"ffmpeg": str(ffmpeg), "ffprobe": str(ffprobe)}
        for label, binary in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)):
            binary.relative_to(runtime_root)
            if not binary.is_file():
                raise RuntimeError(f"bundled {label} is not a file: {binary}")
        report["tests"]["bundle_resolution"] = {
            "ok": True,
            "ffmpeg": str(ffmpeg),
            "ffprobe": str(ffprobe),
        }

        dlls = []
        # On Windows, FFmpeg depends on MinGW/UCRT runtime DLLs that are bundled
        # next to the binary. On Linux/macOS, system runtime libraries (glibc,
        # libSystem) are not bundled and are expected on the target host, so no
        # bundled runtime DLLs are checked.
        if sys.platform == "win32":
            for name in ("libgcc_s_seh-1.dll", "libwinpthread-1.dll"):
                dll = ffmpeg.parent / name
                if not dll.is_file():
                    raise RuntimeError(f"missing bundled runtime DLL next to ffmpeg: {dll}")
                dlls.append({"name": name, "size": dll.stat().st_size, "sha256": _sha256(dll)})
        report["runtime_dlls"] = dlls

        licenses = runtime_root / "licenses" / "ffmpeg" / "LICENSES.txt"
        build_info = runtime_root / "licenses" / "ffmpeg" / "BUILD_INFO.json"
        app_license = runtime_root / "licenses" / "LICENSE"
        for label, document in (("licenses", licenses), ("build_info", build_info),
                                ("application license", app_license)):
            if not document.is_file():
                raise RuntimeError(f"missing bundled {label}: {document}")
        report["licenses"] = {
            "path": str(licenses),
            "size": licenses.stat().st_size,
            "sha256": _sha256(licenses),
        }
        report["build_info"] = {
            "path": str(build_info),
            "size": build_info.stat().st_size,
            "sha256": _sha256(build_info),
        }
        report["application_license"] = {
            "path": str(app_license),
            "size": app_license.stat().st_size,
            "sha256": _sha256(app_license),
        }

        register_builtin_ops()
        y, x = np.mgrid[:32, :32]
        pixels = np.stack((x * 8, y * 8, (x + y) * 4), axis=-1).astype(np.uint8)
        image_stream = io.BytesIO()
        Image.fromarray(pixels, mode="RGB").save(image_stream, format="PNG")
        doc = Document.from_source(SourceImage(image_stream.getvalue(), ".png"))

        codecs = available_video_codecs(runtime_check=False)
        report["available_codecs"] = list(codecs)
        for required in ("libx264", "libx265", "mpeg4"):
            if required not in codecs:
                raise RuntimeError(f"required encoder missing from bundled FFmpeg: {required}")

        gif_path = output / "smoke.gif"
        gif_frames = export_animation(
            doc, str(gif_path), frames=4, fps=8, loop="forever", max_dim=32,
            dither=False, mode="random", project_seed=101,
        )
        with Image.open(gif_path) as gif:
            if gif.format != "GIF" or gif.n_frames != 4 or gif.size != (32, 32):
                raise RuntimeError(f"unexpected GIF output: {gif.format} {gif.n_frames} {gif.size}")
        report["tests"]["gif"] = {
            "ok": True, "frames": gif_frames, "size": gif_path.stat().st_size,
        }

        png_dir = output / "png-sequence"
        png_frames = export_png_sequence(
            doc, str(png_dir), frames=4, fps=8, mode="random", project_seed=101,
            max_dim=32, metadata=True,
        )
        png_files = sorted(png_dir.glob("frame_*.png"))
        metadata = json.loads((png_dir / "animation.json").read_text(encoding="utf-8"))
        if png_frames != 4 or len(png_files) != 4 or metadata.get("frame_count") != 4:
            raise RuntimeError("unexpected PNG sequence output")
        with Image.open(png_files[0]) as frame:
            if frame.size != (32, 32) or frame.format != "PNG":
                raise RuntimeError(f"unexpected PNG frame: {frame.size} {frame.format}")
        report["tests"]["png_sequence"] = {
            "ok": True, "frames": png_frames, "files": len(png_files),
        }

        for codec, expected_name in (("libx264", "h264"), ("libx265", "hevc")):
            mp4_path = output / f"smoke-{codec}.mp4"
            mp4_frames = export_animation_mp4(
                doc, str(mp4_path), frames=4, fps=8, mode="random",
                project_seed=101, codec=codec, quality=28,
            )
            probe = subprocess.run(
                [str(ffprobe), "-v", "error", "-count_frames", "-select_streams", "v:0",
                 "-show_entries", "stream=codec_name,pix_fmt,nb_read_frames,width,height",
                 "-of", "json", str(mp4_path)],
                capture_output=True, text=True, timeout=120, check=False,
            )
            if probe.returncode != 0:
                raise RuntimeError(f"bundled ffprobe failed for {codec}: {probe.stderr[-500:]}")
            streams = json.loads(probe.stdout).get("streams", [])
            if not streams:
                raise RuntimeError(f"no video stream found in {codec} output")
            video = streams[0]
            if (video.get("codec_name") != expected_name
                    or video.get("pix_fmt") != "yuv444p"
                    or int(video.get("nb_read_frames", -1)) != 4
                    or int(video.get("width", 0)) != 32
                    or int(video.get("height", 0)) != 32):
                raise RuntimeError(f"unexpected {codec} output: {video}")
            report["tests"][codec] = {
                "ok": True,
                "frames": mp4_frames,
                "size": mp4_path.stat().st_size,
                "probe": video,
            }

        report["ok"] = True
        return 0
    except Exception as exc:  # pragma: no cover - diagnostic path
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["traceback"] = traceback.format_exc()
        return 1
    finally:
        (output / "self-test.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--self-test":
        raise SystemExit(_run_self_test(sys.argv[2]))
    raise SystemExit(main())
