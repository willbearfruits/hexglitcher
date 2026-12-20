"""Locate the FFmpeg tools used by optional video export.

Official application builds place matching binaries under ``ffmpeg/``. Source
builds may provide them in ``packaging/ffmpeg/<platform>-<architecture>/``.
Environment overrides intentionally take precedence for existing workflows.
"""
from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Optional


def executable_name(tool: str, system: Optional[str] = None) -> str:
    """Return the platform-native name for ffmpeg or ffprobe."""
    if tool not in {"ffmpeg", "ffprobe"}:
        raise ValueError(f"Unsupported multimedia tool: {tool}")
    system = sys.platform if system is None else system
    return f"{tool}.exe" if system in {"win32", "windows"} else tool


def _platform_directory(system: Optional[str] = None,
                        machine: Optional[str] = None) -> str:
    system = sys.platform if system is None else system
    machine = platform.machine() if machine is None else machine
    machine = machine.lower().replace("amd64", "x86_64").replace("aarch64", "arm64")
    if system in {"win32", "windows"}:
        return f"windows-{machine}"
    if system == "darwin":
        return f"macos-{machine}"
    if system.startswith("linux"):
        return f"linux-{machine}"
    return f"{system}-{machine}"


def _is_file(path: Path) -> bool:
    return path.is_file() and (os.name == "nt" or os.access(path, os.X_OK))


def _bundled_candidates(tool: str) -> list[Path]:
    name = executable_name(tool)
    candidates: list[Path] = []

    # PyInstaller one-file extraction directory and one-directory contents.
    runtime_dir = getattr(sys, "_MEIPASS", None)
    if runtime_dir:
        root = Path(runtime_dir)
        candidates.extend((root / "ffmpeg" / name, root / name,
                           root / "_internal" / "ffmpeg" / name))

    # Adjacent to the executable is useful for portable/manual distributions.
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        candidates.extend((app_dir / "ffmpeg" / name,
                           app_dir / "_internal" / "ffmpeg" / name))

    # Development asset directory; never derive paths from the current cwd.
    project_root = Path(__file__).resolve().parents[3]
    candidates.append(project_root / "packaging" / "ffmpeg" /
                      _platform_directory() / name)
    return candidates


def resolve_binary(tool: str) -> str:
    """Resolve an executable using env override, bundle, then PATH.

    An invalid override is ignored so that a packaged or development fallback
    can still work. Raises ``FileNotFoundError`` only if every source fails.
    """
    if tool not in {"ffmpeg", "ffprobe"}:
        raise ValueError(f"Unsupported multimedia tool: {tool}")
    env_name = f"HEXGLITCHER_{tool.upper()}"
    configured = os.environ.get(env_name)
    if configured:
        override = Path(configured).expanduser()
        if _is_file(override):
            return str(override.resolve())

    for candidate in _bundled_candidates(tool):
        if _is_file(candidate):
            return str(candidate.resolve())

    # Preserve the historical behavior where FFPROBE can sit beside an
    # explicitly configured FFMPEG binary without setting a second variable.
    if tool == "ffprobe":
        ffmpeg_override = os.environ.get("HEXGLITCHER_FFMPEG")
        if ffmpeg_override:
            adjacent = Path(ffmpeg_override).expanduser().parent / executable_name(tool)
            if _is_file(adjacent):
                return str(adjacent.resolve())

    path_fallback = shutil.which(tool)
    if path_fallback:
        return path_fallback

    label = "FFmpeg" if tool == "ffmpeg" else "FFprobe"
    override_help = "HEXGLITCHER_FFMPEG" if tool == "ffmpeg" else "HEXGLITCHER_FFPROBE"
    raise FileNotFoundError(
        f"{label} is unavailable. Reinstall the application with its bundled "
        f"multimedia tools, or set {override_help} to an executable path."
    )


def ffmpeg_path() -> str:
    return resolve_binary("ffmpeg")


def ffprobe_path() -> str:
    return resolve_binary("ffprobe")
