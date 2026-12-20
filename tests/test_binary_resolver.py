"""Tests for the centralized FFmpeg and FFprobe lookup policy."""
from pathlib import Path

import pytest

from hexglitcher.io import binary_resolver as resolver


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"test executable")
    path.chmod(0o755)
    return path


@pytest.fixture(autouse=True)
def _clean_overrides(monkeypatch):
    monkeypatch.delenv("HEXGLITCHER_FFMPEG", raising=False)
    monkeypatch.delenv("HEXGLITCHER_FFPROBE", raising=False)


def test_environment_override_has_highest_priority(tmp_path, monkeypatch):
    override = _executable(tmp_path / "custom" / resolver.executable_name("ffmpeg"))
    bundled = _executable(tmp_path / "bundle" / "ffmpeg")
    monkeypatch.setenv("HEXGLITCHER_FFMPEG", str(override))
    monkeypatch.setattr(resolver, "_bundled_candidates", lambda tool: [bundled])
    monkeypatch.setattr(resolver.shutil, "which", lambda tool: "path-fallback")

    assert resolver.resolve_binary("ffmpeg") == str(override.resolve())


def test_ffprobe_environment_override_has_highest_priority(tmp_path, monkeypatch):
    override = _executable(tmp_path / "custom" / resolver.executable_name("ffprobe"))
    bundled = _executable(tmp_path / "bundle" / "ffprobe")
    monkeypatch.setenv("HEXGLITCHER_FFPROBE", str(override))
    monkeypatch.setattr(resolver, "_bundled_candidates", lambda tool: [bundled])
    monkeypatch.setattr(resolver.shutil, "which", lambda tool: "path-fallback")

    assert resolver.resolve_binary("ffprobe") == str(override.resolve())


def test_bundled_binary_precedes_path(tmp_path, monkeypatch):
    bundled = _executable(tmp_path / "_MEIPASS" / "ffmpeg" / "ffprobe")
    monkeypatch.setattr(resolver, "_bundled_candidates", lambda tool: [bundled])
    monkeypatch.setattr(resolver.shutil, "which", lambda tool: "path-fallback")

    assert resolver.resolve_binary("ffprobe") == str(bundled.resolve())


def test_path_is_development_fallback(monkeypatch):
    monkeypatch.setattr(resolver, "_bundled_candidates", lambda tool: [])
    monkeypatch.setattr(resolver.shutil, "which", lambda tool: f"/usr/bin/{tool}")

    assert resolver.resolve_binary("ffmpeg") == "/usr/bin/ffmpeg"


@pytest.mark.parametrize("tool", ["ffmpeg", "ffprobe"])
def test_missing_binary_has_actionable_error(tool, monkeypatch):
    monkeypatch.setattr(resolver, "_bundled_candidates", lambda name: [])
    monkeypatch.setattr(resolver.shutil, "which", lambda name: None)

    with pytest.raises(FileNotFoundError, match="Reinstall the application") as error:
        resolver.resolve_binary(tool)
    assert f"HEXGLITCHER_{tool.upper()}" in str(error.value)


def test_invalid_override_falls_back_to_bundle(tmp_path, monkeypatch):
    bundled = _executable(tmp_path / "ffmpeg")
    monkeypatch.setenv("HEXGLITCHER_FFMPEG", str(tmp_path / "does-not-exist"))
    monkeypatch.setattr(resolver, "_bundled_candidates", lambda tool: [bundled])
    monkeypatch.setattr(resolver.shutil, "which", lambda tool: None)

    assert resolver.resolve_binary("ffmpeg") == str(bundled.resolve())


def test_ffprobe_can_be_adjacent_to_ffmpeg_override(tmp_path, monkeypatch):
    ffmpeg = _executable(tmp_path / resolver.executable_name("ffmpeg"))
    ffprobe = _executable(tmp_path / resolver.executable_name("ffprobe"))
    monkeypatch.setenv("HEXGLITCHER_FFMPEG", str(ffmpeg))
    monkeypatch.setattr(resolver, "_bundled_candidates", lambda tool: [])
    monkeypatch.setattr(resolver.shutil, "which", lambda tool: None)

    assert resolver.ffprobe_path() == str(ffprobe.resolve())


def test_bundled_ffprobe_precedes_adjacent_to_ffmpeg_override(tmp_path, monkeypatch):
    override_ffmpeg = _executable(tmp_path / "override" / "ffmpeg")
    adjacent_ffprobe = _executable(tmp_path / "override" / "ffprobe")
    bundled_ffprobe = _executable(tmp_path / "bundle" / "ffprobe")
    monkeypatch.setenv("HEXGLITCHER_FFMPEG", str(override_ffmpeg))
    monkeypatch.setattr(resolver, "_bundled_candidates", lambda tool: [bundled_ffprobe])
    monkeypatch.setattr(resolver.shutil, "which", lambda tool: None)

    assert resolver.ffprobe_path() == str(bundled_ffprobe.resolve())
    assert adjacent_ffprobe.exists()


@pytest.mark.parametrize(
    ("system", "tool", "expected"),
    [("win32", "ffmpeg", "ffmpeg.exe"), ("windows", "ffprobe", "ffprobe.exe"),
     ("darwin", "ffmpeg", "ffmpeg"), ("linux", "ffprobe", "ffprobe")],
)
def test_platform_executable_names(system, tool, expected):
    assert resolver.executable_name(tool, system) == expected


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [("win32", "AMD64", "windows-x86_64"),
     ("darwin", "arm64", "macos-arm64"),
     ("darwin", "x86_64", "macos-x86_64"),
     ("linux", "x86_64", "linux-x86_64"),
     ("linux", "aarch64", "linux-arm64")],
)
def test_platform_asset_directory_names(system, machine, expected):
    assert resolver._platform_directory(system, machine) == expected


def test_pyinstaller_one_file_runtime_directory_is_searched(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    binary = _executable(runtime / "ffmpeg" / resolver.executable_name("ffmpeg"))
    monkeypatch.setattr(resolver.sys, "_MEIPASS", str(runtime), raising=False)
    monkeypatch.setattr(resolver.sys, "frozen", True, raising=False)
    monkeypatch.setattr(resolver.sys, "executable", str(tmp_path / "HexGlitcher.exe"))
    monkeypatch.setattr(resolver, "_platform_directory", lambda: "windows-x86_64")
    monkeypatch.setattr(resolver.shutil, "which", lambda tool: None)

    assert str(binary) in [str(path) for path in resolver._bundled_candidates("ffmpeg")]
    assert resolver.resolve_binary("ffmpeg") == str(binary.resolve())


def test_unknown_tool_is_rejected():
    with pytest.raises(ValueError, match="Unsupported"):
        resolver.resolve_binary("ffplay")
