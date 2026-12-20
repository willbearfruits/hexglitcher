#!/usr/bin/env bash
# Build standalone macOS .app bundle using PyInstaller.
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
    *)      die "Unsupported macOS architecture: $ARCH" ;;
esac

FFMPEG_DIR="$PROJECT_ROOT/packaging/ffmpeg/$MACOS_TARGET"
FFMPEG="$FFMPEG_DIR/ffmpeg"
FFPROBE="$FFMPEG_DIR/ffprobe"
LICENSES="$FFMPEG_DIR/LICENSES.txt"
BUILD_INFO="$FFMPEG_DIR/BUILD_INFO.json"
SPEC_FILE="$PROJECT_ROOT/packaging/pyinstaller/hexglitcher.spec"
ENTRY_FILE="$PROJECT_ROOT/packaging/pyinstaller/entry.py"
APP_NAME="HexGlitcher"
DIST_DIR="$PROJECT_ROOT/dist"
BUILD_DIR="$PROJECT_ROOT/build"
ICON_PNG="$PROJECT_ROOT/icon.png"
ICON_ICNS="$PROJECT_ROOT/icon.icns"
APP_BUNDLE="$DIST_DIR/${APP_NAME}.app"
ZIP_NAME="${APP_NAME}-macOS-${ARCH}.zip"
ZIP_PATH="$DIST_DIR/$ZIP_NAME"

# create_zip re-creates the ZIP from the .app in DIST_DIR and validates the
# archive contents. It is shared by the full build and by --zip-only mode,
# so both use the same code path.
create_zip() {
    log "Creating ZIP archive: $ZIP_PATH"
    rm -f -- "$ZIP_PATH"
    cd -- "$DIST_DIR"
    zip -r "$ZIP_NAME" "$APP_NAME.app" || die "Failed to create ZIP archive."
    cd -- "$PROJECT_ROOT"

    # Verify the ZIP archive
    [[ -f "$ZIP_PATH" ]] || die "ZIP archive not created: $ZIP_PATH"
    [[ -s "$ZIP_PATH" ]] || die "ZIP archive is empty: $ZIP_PATH"
    command -v unzip >/dev/null 2>&1 || die "unzip is required to verify ZIP archive."
    unzip -t "$ZIP_PATH" >/dev/null 2>&1 || die "ZIP archive is corrupted or unreadable: $ZIP_PATH"

    # unzip -Z1 lists archive entry names only (no directory entries), so the
    # required-entry checks below are independent of entry order and of
    # whether explicit directory entries exist in the archive.
    unzip -Z1 "$ZIP_PATH" 2>/dev/null | grep -qx "${APP_NAME}.app/Contents/Info.plist" \
        || die "ZIP archive does not contain ${APP_NAME}.app/Contents/Info.plist: $ZIP_PATH"
    unzip -Z1 "$ZIP_PATH" 2>/dev/null | grep -qx "${APP_NAME}.app/Contents/MacOS/${APP_NAME}" \
        || die "ZIP archive does not contain executable: ${APP_NAME}.app/Contents/MacOS/${APP_NAME}"
    unzip -Z1 "$ZIP_PATH" 2>/dev/null | grep -qx "${APP_NAME}.app/Contents/Frameworks/ffmpeg/ffmpeg" \
        || die "ZIP archive does not contain ${APP_NAME}.app/Contents/Frameworks/ffmpeg/ffmpeg: $ZIP_PATH"
    unzip -Z1 "$ZIP_PATH" 2>/dev/null | grep -qx "${APP_NAME}.app/Contents/Frameworks/ffmpeg/ffprobe" \
        || die "ZIP archive does not contain ${APP_NAME}.app/Contents/Frameworks/ffmpeg/ffprobe: $ZIP_PATH"
    # Licenses and BUILD_INFO may be stored anywhere under the bundle.
    unzip -Z1 "$ZIP_PATH" 2>/dev/null | grep -qE "^${APP_NAME}\\.app/.*/(LICENSES\\.txt|BUILD_INFO\\.json)$" \
        || die "ZIP archive does not contain licenses/BUILD_INFO under ${APP_NAME}.app/: $ZIP_PATH"
    log "Created ZIP: $ZIP_PATH"
}

# --zip-only mode: only (re)create the ZIP from the existing .app;
# skip all FFmpeg build/verify and PyInstaller steps.
ZIP_ONLY=0
if (( $# )); then
    for arg in "$@"; do
        case "$arg" in
            --zip-only) ZIP_ONLY=1 ;;
            *) die "Unknown argument: $arg" ;;
        esac
    done
fi
if (( ZIP_ONLY )); then
    [[ -d "$APP_BUNDLE" ]] || die "ZIP-only mode requires an existing .app bundle: $APP_BUNDLE"
    command -v zip >/dev/null 2>&1 || die "zip is required in zip-only mode."
    command -v unzip >/dev/null 2>&1 || die "unzip is required in zip-only mode."
    create_zip
    exit 0
fi

[[ "$(uname -s)" == Darwin ]] || die "Native macOS is required; found $(uname -s)."

# Check that FFmpeg package exists
for f in "$FFMPEG" "$FFPROBE" "$LICENSES" "$BUILD_INFO"; do
    [[ -f "$f" ]] || die "Missing FFmpeg package file: $f. Run ffmpeg-build.sh first."
done
log "Using FFmpeg package: $FFMPEG_DIR"

# Check PyInstaller availability
command -v pyinstaller >/dev/null 2>&1 || die "PyInstaller is not installed. Run: pip install pyinstaller"

# Verify spec syntax
python3 -c "import ast; ast.parse(open('$SPEC_FILE', encoding='utf-8').read()); print('spec syntax OK')" || \
    die "PyInstaller spec has syntax errors."

# Convert icon.png to .icns if icon.icns does not exist
if [[ ! -f "$ICON_ICNS" ]]; then
    if [[ -f "$ICON_PNG" ]]; then
        log "Converting icon.png to icon.icns using iconutil..."
        ICONSET_DIR="$BUILD_DIR/HexGlitcher.iconset"
        rm -rf -- "$ICONSET_DIR"
        mkdir -p "$ICONSET_DIR"
        # Generate standard macOS icon sizes
        for size in 16 32 64 128 256 512 1024; do
            sips -z "$size" "$size" "$ICON_PNG" --out "$ICONSET_DIR/icon_${size}x${size}.png" 2>/dev/null || \
                die "sips failed for size ${size}"
            if [[ "$size" -le 512 ]]; then
                half=$((size / 2))
                sips -z "$half" "$half" "$ICON_PNG" --out "$ICONSET_DIR/icon_${size}x${size}@2x.png" 2>/dev/null || \
                    die "sips failed for @2x size ${size}"
            fi
        done
        iconutil -c icns "$ICONSET_DIR" --output "$ICON_ICNS" || \
            die "iconutil failed to create icon.icns"
        log "Created icon.icns"
    else
        log "WARNING: icon.png not found. Building without custom icon."
    fi
fi

# Set FFmpeg environment overrides for the spec
export HEXGLITCHER_FFMPEG="$FFMPEG"
export HEXGLITCHER_FFPROBE="$FFPROBE"
export HEXGLITCHER_FFMPEG_LICENSES="$LICENSES"
export HEXGLITCHER_FFMPEG_BUILD_INFO="$BUILD_INFO"

# Clean previous PyInstaller build artifacts (only PyInstaller's own dirs, not dist/)
if [[ -d "$BUILD_DIR" ]]; then
    log "Cleaning PyInstaller build directory: $BUILD_DIR"
    rm -rf -- "$BUILD_DIR"
fi

log "Building standalone .app with PyInstaller for macOS ${ARCH}..."
set +e
python3 -m PyInstaller --noconfirm --log-level=INFO "$SPEC_FILE"
pyi_status=$?
set -e
if [[ $pyi_status -ne 0 ]]; then
    die "PyInstaller build failed with exit code $pyi_status."
fi
log "PyInstaller build completed successfully."

# Verify the .app bundle was created
if [[ ! -d "$APP_BUNDLE" ]]; then
    die "Expected .app bundle not found: $APP_BUNDLE"
fi
log "Created .app bundle: $APP_BUNDLE"

# Verify bundled FFmpeg/FFprobe exist inside .app
# PyInstaller's BUNDLE layout rules put binaries under Contents/Frameworks
# (data files go to Contents/Resources), so the bundled FFmpeg/FFprobe
# must be looked up under Contents/Frameworks/ffmpeg/.
APP_CONTENTS="$APP_BUNDLE/Contents"
APP_MACOS="$APP_CONTENTS/MacOS"
BUNDLED_FFMPEG="$APP_CONTENTS/Frameworks/ffmpeg/ffmpeg"
BUNDLED_FFPROBE="$APP_CONTENTS/Frameworks/ffmpeg/ffprobe"
if [[ ! -x "$BUNDLED_FFMPEG" ]]; then
    die "Bundled ffmpeg not found or not executable: $BUNDLED_FFMPEG"
fi
if [[ ! -x "$BUNDLED_FFPROBE" ]]; then
    die "Bundled ffprobe not found or not executable: $BUNDLED_FFPROBE"
fi
log "Bundled ffmpeg and ffprobe verified inside .app"

# Create ZIP archive (validated inside create_zip).
create_zip

log "macOS .app build complete."
log "App bundle: $APP_BUNDLE"
log "ZIP archive: $ZIP_PATH"
