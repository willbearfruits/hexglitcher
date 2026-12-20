#!/usr/bin/env bash
# HexGlitcher Evolution standalone macOS build script.
# Orchestrates: FFmpeg build → FFmpeg verification → PyInstaller .app build → ZIP packaging.
#
# Usage: bash packaging/builders/macos/build.sh [--clean] [--preflight] [--zip-only]
#
#   --clean      Remove transient build directories before building.
#   --preflight  Check environment, paths, tools, and configuration without
#                downloading or compiling anything. Safe to run repeatedly.
#   --zip-only   Re-create ZIP archive from existing dist/HexGlitcher.app
#                without re-running FFmpeg build or PyInstaller.
set -euo pipefail
IFS=$'\n\t'

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '[%s] %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*"; }

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/../../.." && pwd -P)"
ARCH="$(uname -m)"
case "$ARCH" in
    arm64)  MACOS_TARGET="macos-arm64" ;;
    x86_64) MACOS_TARGET="macos-x86_64" ;;
    *)      die "Unsupported macOS architecture: $ARCH. Only arm64 (Apple Silicon) and x86_64 (Intel) are supported." ;;
esac

FFMPEG_BUILD="$SCRIPT_DIR/ffmpeg-build.sh"
APP_BUILD="$SCRIPT_DIR/app-build.sh"
VERIFY_SCRIPT="$SCRIPT_DIR/verify.sh"
DEST_DIR="$PROJECT_ROOT/packaging/ffmpeg/$MACOS_TARGET"

CLEAN=0
PREFLIGHT=0
ZIP_ONLY=0
if (($#)); then
    for arg in "$@"; do
        case "$arg" in
            --clean)    CLEAN=1 ;;
            --preflight) PREFLIGHT=1 ;;
            --zip-only) ZIP_ONLY=1 ;;
            *)          printf 'Usage: %s [--clean] [--preflight] [--zip-only]\n' "$0" >&2; exit 2 ;;
        esac
    done
fi

[[ "$(uname -s)" == Darwin ]] || die "Native macOS is required; found $(uname -s)."

# Make helper scripts executable
chmod +x "$FFMPEG_BUILD" "$APP_BUILD" "$VERIFY_SCRIPT"

# Python version check — PyInstaller 6.x does not support Python 3.14+ yet.
check_python_version() {
    local pyver
    pyver="$(python3 --version 2>&1 | awk '{print $2}')"
    if [[ -z "$pyver" ]]; then
        die "Cannot determine python3 version."
    fi
    local major minor
    major="${pyver%%.*}"
    minor="${pyver#*.}"
    minor="${minor%%.*}"
    log "Python version: $pyver"
    if (( major > 3 || (major == 3 && minor >= 14) )); then
        die "Python $pyver is not supported. PyInstaller 6.x requires Python 3.10–3.13. Use python3.11 or python3.12."
    fi
    if (( major < 3 || (major == 3 && minor < 10) )); then
        die "Python $pyver is too old. Python >= 3.10 is required (see pyproject.toml)."
    fi
}

check_python_version

log "============================================================"
log "HexGlitcher Evolution standalone macOS build"
log "Architecture: $ARCH"
log "Project root: $PROJECT_ROOT"
log "Preflight mode: $PREFLIGHT"
log "============================================================"

if ((PREFLIGHT)); then
    log "=== Preflight: checking environment and configuration ==="
    log "OK: macOS detected"
    log "OK: Architecture $ARCH supported"
    log "OK: Python version check passed"
    log "OK: Helper scripts executable"
    [[ -x "$FFMPEG_BUILD" ]] || die "FFmpeg builder not executable: $FFMPEG_BUILD"
    [[ -x "$APP_BUILD" ]] || die "App builder not executable: $APP_BUILD"
    [[ -x "$VERIFY_SCRIPT" ]] || die "Verify script not executable: $VERIFY_SCRIPT"
    log "OK: All helper scripts exist and are executable"
    [[ -f "$PROJECT_ROOT/packaging/pyinstaller/hexglitcher.spec" ]] || \
        die "PyInstaller spec not found: $PROJECT_ROOT/packaging/pyinstaller/hexglitcher.spec"
    log "OK: PyInstaller spec exists"
    [[ -f "$PROJECT_ROOT/packaging/pyinstaller/entry.py" ]] || \
        die "PyInstaller entry point not found: $PROJECT_ROOT/packaging/pyinstaller/entry.py"
    log "OK: PyInstaller entry point exists"
    [[ -f "$PROJECT_ROOT/pyproject.toml" ]] || \
        die "pyproject.toml not found: $PROJECT_ROOT/pyproject.toml"
    log "OK: pyproject.toml exists"
    [[ -d "$PROJECT_ROOT/src" ]] || die "Source directory not found: $PROJECT_ROOT/src"
    log "OK: Source directory exists"
    log "OK: Destination directory would be: $DEST_DIR"
    log ""
    log "Preflight check complete. All good — ready for full build."
    log "Run without --preflight to perform the actual build."
    exit 0
fi

# --zip-only mode: only (re)create the ZIP from the existing .app.
# Skip FFmpeg build/verify and PyInstaller stages entirely.
if (( ZIP_ONLY )); then
    bash "$APP_BUILD" --zip-only || die "ZIP-only packaging failed."
    exit 0
fi

# Stage 1: Build FFmpeg + FFprobe
log ""
log "=== Stage 1: Building FFmpeg $ARCH ==="
bash "$FFMPEG_BUILD" "${@:1:$#}" || die "FFmpeg build failed."

# Stage 2: Verify FFmpeg + FFprobe
log ""
log "=== Stage 2: Verifying FFmpeg $ARCH ==="
bash "$VERIFY_SCRIPT" "$DEST_DIR" || die "FFmpeg verification failed."

# Stage 3: Build standalone .app with PyInstaller
log ""
log "=== Stage 3: Building standalone .app ==="
bash "$APP_BUILD" || die "PyInstaller .app build failed."

log ""
log "============================================================"
log "Build complete!"
log "Architecture: $ARCH"
log "App bundle: $PROJECT_ROOT/dist/HexGlitcher.app"
log "ZIP archive: $PROJECT_ROOT/dist/HexGlitcher-macOS-$ARCH.zip"
log "FFmpeg package: $DEST_DIR/"
log "============================================================"
