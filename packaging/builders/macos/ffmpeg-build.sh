#!/usr/bin/env bash
# macOS FFmpeg/FFprobe builder for HexGlitcher.
# Native macOS build using Apple clang. Never cross-compiles.
set -euo pipefail
IFS=$'\n\t'

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '[%s] %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*"; }

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/../../.." && pwd -P)"
WORK_ROOT="$SCRIPT_DIR/work"
SOURCE_DIR="$WORK_ROOT/sources"
BUILD_DIR="$WORK_ROOT/build"
PREFIX="$WORK_ROOT/prefix"
LOG_DIR="$WORK_ROOT/logs"
STAGE_DIR="$WORK_ROOT/stage-macos-$(uname -m)"
DEST_DIR="$PROJECT_ROOT/packaging/ffmpeg/macos-$(uname -m)"

FFMPEG_VERSION="9.1"
FFMPEG_ARCHIVE="ffmpeg-${FFMPEG_VERSION}.tar.xz"
FFMPEG_URL="https://ffmpeg.org/releases/${FFMPEG_ARCHIVE}"
FFMPEG_SIG_URL="${FFMPEG_URL}.asc"
FFMPEG_KEY_URL="https://ffmpeg.org/ffmpeg-devel.asc"
FFMPEG_KEY_FILE="ffmpeg-release-signing-key.asc"
FFMPEG_SIGNING_FINGERPRINT="FCF986EA15E6E293A5644F10B4322F04D67658D8"
X264_REVISION="0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee"
X264_REPOSITORY="https://code.videolan.org/videolan/x264.git"
X265_VERSION="4.3"
X265_REVISION="e9b8812"
X265_ARCHIVE="x265_${X265_VERSION}.tar.gz"
X265_URL="https://github.com/Multicorewareinc/x265/releases/download/${X265_VERSION}/${X265_ARCHIVE}"
X265_SHA256="83c53e4c8bbb8f1e33ed59e10a7d621d1d7801ca853910c3eb41f038b8ffb121"

ARCH="$(uname -m)"
case "$ARCH" in
    arm64)  FFMPEG_ARCH="arm64" ;;
    x86_64) FFMPEG_ARCH="x86_64" ;;
    *)      die "Unsupported macOS architecture: $ARCH. Only arm64 (Apple Silicon) and x86_64 (Intel) are supported." ;;
esac

usage() {
    cat <<'EOF'
Usage: packaging/builders/macos/ffmpeg-build.sh [--clean]

  --clean  Remove this builder's transient build/log/staging directories.
           Verified source archives and installed x264/x265 libraries are kept.
EOF
}

is_ascii_path() {
    local LC_ALL=C
    [[ "$1" != *[![:print:]]* ]]
}

on_error() {
    local status=$?
    printf 'ERROR: command failed (status %s) at line %s. See logs under %s.\n' \
        "$status" "${BASH_LINENO[0]:-unknown}" "$LOG_DIR" >&2
    exit "$status"
}
trap on_error ERR

CLEAN=0
if (($#)); then
    [[ $# -eq 1 && "$1" == "--clean" ]] || { usage >&2; exit 2; }
    CLEAN=1
fi

[[ "$(uname -s)" == "Darwin" ]] || die "Native macOS is required; found $(uname -s)."

for path in "$SCRIPT_DIR" "$PROJECT_ROOT" "$WORK_ROOT" "$DEST_DIR"; do
    is_ascii_path "$path" || die "Build path contains non-ASCII characters: $path. Move the project to an ASCII-only path and retry."
done
if [[ -n "${TMPDIR:-}" ]]; then
    is_ascii_path "$TMPDIR" || die "TMPDIR contains non-ASCII characters: $TMPDIR. Set TMPDIR to an ASCII-only path and retry."
fi

# Check Xcode Command Line Tools
if ! xcode-select -p >/dev/null 2>&1; then
    die "Xcode Command Line Tools are not installed. Run: xcode-select --install"
fi

# Detect SDK path and deployment target
SDK_PATH="$(xcrun --sdk macosx --show-sdk-path 2>/dev/null || true)"
if [[ -z "$SDK_PATH" ]]; then
    die "Cannot determine macOS SDK path. Ensure Xcode Command Line Tools are installed."
fi
MACOSX_DEPLOYMENT_TARGET="$(sw_vers -productVersion | awk -F. '{print $1"."$2}')"
export MACOSX_DEPLOYMENT_TARGET

required_tools=(clang cmake nasm pkg-config git curl gpg tar xz shasum python3 otool file lipo sysctl awk sed grep uname realpath find tee chmod install date head cat mkdir mv rm basename)
missing_tools=()
for tool in "${required_tools[@]}"; do
    command -v "$tool" >/dev/null 2>&1 || missing_tools+=("$tool")
done
if ((${#missing_tools[@]})); then
    printf 'Missing required commands: %s\n' "${missing_tools[*]}" >&2
    printf 'Install missing tools via Homebrew or Xcode Command Line Tools.\n' >&2
    exit 2
fi

# Prevent cleanup from following a substituted symlink
[[ "$WORK_ROOT" == "$SCRIPT_DIR/work" ]] || die "Unsafe builder work path."
if [[ -L "$WORK_ROOT" ]]; then die "Refusing to use a symlink as the builder work directory."; fi
if ((CLEAN)); then
    for path in "$BUILD_DIR" "$LOG_DIR" "$STAGE_DIR"; do
        [[ "$path" == "$WORK_ROOT/"* ]] || die "Unsafe cleanup path: $path"
        [[ -L "$path" ]] && die "Refusing to clean symlink: $path"
        rm -rf -- "$path"
    done
fi

# Always start from fresh transient build products. Keep verified sources.
for path in "$BUILD_DIR" "$STAGE_DIR"; do
    [[ "$path" == "$WORK_ROOT/"* ]] || die "Unsafe build cleanup path: $path"
    [[ -L "$path" ]] && die "Refusing to clean symlink: $path"
    rm -rf -- "$path"
done

[[ "$DEST_DIR" == "$PROJECT_ROOT/packaging/ffmpeg/macos-${ARCH}" ]] || \
    die "Unsafe output path: $DEST_DIR"
[[ ! -L "$PROJECT_ROOT/packaging/ffmpeg" ]] || die "Refusing symlinked packaging/ffmpeg directory."
if [[ -L "$DEST_DIR" ]]; then
    die "Refusing symlinked output directory: $DEST_DIR"
fi
if [[ -e "$DEST_DIR" ]]; then
    [[ -d "$DEST_DIR" ]] || die "Output path exists and is not a directory: $DEST_DIR"
    [[ -z "$(find "$DEST_DIR" -mindepth 1 -maxdepth 1 -print -quit)" ]] || \
        die "Refusing to overwrite non-empty output directory: $DEST_DIR"
fi

for path in "$SOURCE_DIR" "$BUILD_DIR" "$PREFIX" "$LOG_DIR" "$STAGE_DIR"; do
    [[ ! -L "$path" ]] || die "Builder directory must not be a symlink: $path"
    [[ ! -e "$path" || -d "$path" ]] || die "Builder path is not a directory: $path"
done
mkdir -p "$SOURCE_DIR" "$BUILD_DIR" "$PREFIX" "$LOG_DIR" "$STAGE_DIR"
for path in "$SOURCE_DIR" "$BUILD_DIR" "$PREFIX" "$LOG_DIR" "$STAGE_DIR"; do
    [[ -d "$path" && ! -L "$path" ]] || die "Builder directory must be a real directory, not a symlink: $path"
    [[ "$path" == "$WORK_ROOT/"* ]] || die "Builder directory escapes work root: $path"
done
BUILD_LOG="$LOG_DIR/build-$(date -u '+%Y%m%dT%H%M%SZ')-$$.log"
exec > >(tee -a "$BUILD_LOG") 2>&1
log "Project root: $PROJECT_ROOT"
log "Distribution: macOS $(sw_vers -productVersion); target: macOS ${ARCH}"
log "SDK path: $SDK_PATH"
log "Deployment target: $MACOSX_DEPLOYMENT_TARGET"
log "Build log: $BUILD_LOG"

download() {
    local url="$1" destination="$2"
    [[ ! -L "$destination" && ! -L "$destination.part" ]] || die "Refusing symlinked download path: $destination"
    [[ ! -e "$destination" || -f "$destination" ]] || die "Download destination is not a regular file: $destination"
    if [[ -s "$destination" ]]; then
        log "Using existing download: $destination"
        return
    fi
    log "Downloading pinned source: $url"
    curl --fail --location --retry 3 --output "$destination.part" "$url"
    mv -- "$destination.part" "$destination"
}

hash_file() { shasum -a 256 "$1" | awk '{print $1}'; }

download "$FFMPEG_URL" "$SOURCE_DIR/$FFMPEG_ARCHIVE"
download "$FFMPEG_SIG_URL" "$SOURCE_DIR/${FFMPEG_ARCHIVE}.asc"
download "$FFMPEG_KEY_URL" "$SOURCE_DIR/$FFMPEG_KEY_FILE"
download "$X265_URL" "$SOURCE_DIR/$X265_ARCHIVE"

# Verify FFmpeg release signature
# Use a short-lived GPG home in TMPDIR (or /tmp fallback) to avoid macOS
# Unix socket path length limits (gpg-agent creates sockets inside GNUPGHOME).
GPG_HOME="${TMPDIR:-/tmp}"
GPG_HOME="${GPG_HOME%/}"
GNUPGHOME="$GPG_HOME/hg-gpg-$$"
export GNUPGHOME
[[ ! -L "$GNUPGHOME" ]] || die "Refusing symlinked GPG home: $GNUPGHOME"
mkdir -p "$GNUPGHOME"
chmod 700 "$GNUPGHOME"

# Ensure the temporary GPG home is removed on exit or error.
cleanup_gpg_home() {
    if [[ -n "${GNUPGHOME:-}" && -d "$GNUPGHOME" ]]; then
        rm -rf -- "$GNUPGHOME"
    fi
}
trap cleanup_gpg_home EXIT

gpg --batch --import "$SOURCE_DIR/$FFMPEG_KEY_FILE"
actual_fingerprint="$(gpg --batch --with-colons --fingerprint "$FFMPEG_SIGNING_FINGERPRINT" |
    awk -F: '$1 == "fpr" { print toupper($10); exit }')"
[[ "$actual_fingerprint" == "$FFMPEG_SIGNING_FINGERPRINT" ]] || \
    die "FFmpeg signing key fingerprint mismatch (got '${actual_fingerprint:-none}')."
gpg --batch --verify "$SOURCE_DIR/${FFMPEG_ARCHIVE}.asc" "$SOURCE_DIR/$FFMPEG_ARCHIVE"
FFMPEG_SHA256="$(hash_file "$SOURCE_DIR/$FFMPEG_ARCHIVE")"

# x265 SHA-256
actual_x265_sha="$(hash_file "$SOURCE_DIR/$X265_ARCHIVE")"
[[ "$actual_x265_sha" == "$X265_SHA256" ]] || \
    die "x265 archive SHA-256 mismatch: expected $X265_SHA256, got $actual_x265_sha."

# x264 pinned git commit
X264_CHECKOUT="$SOURCE_DIR/x264-${X264_REVISION}"
if [[ -L "$X264_CHECKOUT" ]]; then
    die "Refusing symlinked x264 checkout: $X264_CHECKOUT"
elif [[ -e "$X264_CHECKOUT" && ! -d "$X264_CHECKOUT/.git" ]]; then
    die "Unexpected existing path at pinned x264 checkout; inspect it manually: $X264_CHECKOUT"
elif [[ ! -d "$X264_CHECKOUT/.git" ]]; then
    mkdir -p "$X264_CHECKOUT"
    git -C "$X264_CHECKOUT" init
    git -C "$X264_CHECKOUT" remote add origin "$X264_REPOSITORY"
fi
origin_url="$(git -C "$X264_CHECKOUT" remote get-url origin 2>/dev/null || true)"
[[ "$origin_url" == "$X264_REPOSITORY" ]] || die "Unexpected x264 checkout origin: ${origin_url:-none}"
if [[ "$(git -C "$X264_CHECKOUT" rev-parse HEAD 2>/dev/null || true)" != "$X264_REVISION" ]]; then
    git -C "$X264_CHECKOUT" fetch --no-tags --depth=1 origin "$X264_REVISION"
    git -C "$X264_CHECKOUT" checkout --detach FETCH_HEAD
fi
git -C "$X264_CHECKOUT" diff --quiet --exit-code || die "Pinned x264 checkout has modified tracked files."
actual_x264_revision="$(git -C "$X264_CHECKOUT" rev-parse HEAD)"
[[ "$actual_x264_revision" == "$X264_REVISION" ]] || \
    die "x264 revision mismatch: expected $X264_REVISION, got $actual_x264_revision."
X264_ARCHIVE="$SOURCE_DIR/x264-${X264_REVISION}.tar.gz"
[[ ! -L "$SOURCE_DIR/x264-${X264_REVISION}.expected.tar.gz" ]] || \
    die "Refusing symlinked temporary x264 archive path."
git -C "$X264_CHECKOUT" archive --format=tar.gz --prefix="x264-${X264_REVISION}/" \
    "$X264_REVISION" > "$SOURCE_DIR/x264-${X264_REVISION}.expected.tar.gz"
expected_x264_sha="$(hash_file "$SOURCE_DIR/x264-${X264_REVISION}.expected.tar.gz")"
if [[ -s "$X264_ARCHIVE" ]]; then
    [[ "$(hash_file "$X264_ARCHIVE")" == "$expected_x264_sha" ]] || \
        die "Existing x264 source archive does not match the pinned commit archive."
    rm -- "$SOURCE_DIR/x264-${X264_REVISION}.expected.tar.gz"
else
    mv -- "$SOURCE_DIR/x264-${X264_REVISION}.expected.tar.gz" "$X264_ARCHIVE"
fi
X264_SHA256="$expected_x264_sha"

log "Verified FFmpeg 9.1 signature; archive SHA-256: $FFMPEG_SHA256"
log "Verified x264 commit $actual_x264_revision; source archive SHA-256: $X264_SHA256"
log "Verified x265 ${X265_VERSION} (${X265_REVISION}); archive SHA-256: $actual_x265_sha"

# Extract sources
FFMPEG_SRC="$BUILD_DIR/ffmpeg-${FFMPEG_VERSION}"
X264_SRC="$BUILD_DIR/x264-${X264_REVISION}"
X265_SRC="$BUILD_DIR/x265-${X265_VERSION}"
mkdir -p "$FFMPEG_SRC" "$X264_SRC" "$X265_SRC"
tar -xJf "$SOURCE_DIR/$FFMPEG_ARCHIVE" -C "$FFMPEG_SRC" --strip-components=1
tar -xzf "$X264_ARCHIVE" -C "$X264_SRC" --strip-components=1
tar -xzf "$SOURCE_DIR/$X265_ARCHIVE" -C "$X265_SRC" --strip-components=1

# Configure environment for static codec builds
mkdir -p "$PREFIX/lib/pkgconfig" "$PREFIX/include"
PKG_CONFIG="$(command -v pkg-config)"
PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig"
export PKG_CONFIG PKG_CONFIG_PATH
unset PKG_CONFIG_LIBDIR PKG_CONFIG_SYSROOT_DIR
log "pkg-config executable: $PKG_CONFIG"
log "pkg-config search path: $PKG_CONFIG_PATH"

# Compiler flags for macOS SDK
SDK_MIN_FLAG="-mmacosx-version-min=${MACOSX_DEPLOYMENT_TARGET}"
ARCH_FLAG="-arch ${FFMPEG_ARCH}"
export CFLAGS="-isysroot ${SDK_PATH} ${SDK_MIN_FLAG} ${ARCH_FLAG}"
export CXXFLAGS="-isysroot ${SDK_PATH} ${SDK_MIN_FLAG} ${ARCH_FLAG}"
export LDFLAGS="-isysroot ${SDK_PATH} ${SDK_MIN_FLAG} ${ARCH_FLAG} -Wl,-headerpad_max_install_names"
export PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig:$PKG_CONFIG_PATH"

x264_pc="$PREFIX/lib/pkgconfig/x264.pc"
x264_lib="$PREFIX/lib/libx264.a"
x265_pc="$PREFIX/lib/pkgconfig/x265.pc"
x265_lib="$PREFIX/lib/libx265.a"
X264_ARGS=("--prefix=$PREFIX" --enable-static --disable-shared --disable-cli
    --enable-pic --disable-opencl --bit-depth=8 --chroma-format=all)
X265_CMAKE_ARGS=(
    -DCMAKE_BUILD_TYPE=Release "-DCMAKE_INSTALL_PREFIX=$PREFIX"
    -DENABLE_SHARED=OFF -DENABLE_CLI=OFF -DENABLE_LIBNUMA=OFF -DENABLE_ASSEMBLY=ON
    -DCMAKE_OSX_SYSROOT="${SDK_PATH}"
    -DCMAKE_OSX_ARCHITECTURES="${FFMPEG_ARCH}"
    -DCMAKE_OSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET}"
)

prefix_codec_files=0
for path in "$x264_pc" "$x264_lib" "$x265_pc" "$x265_lib"; do
    [[ ! -e "$path" ]] || ((prefix_codec_files += 1))
done
if ((prefix_codec_files == 4)); then
    x264_installed_version="$($PKG_CONFIG --modversion x264)"
    x265_installed_version="$($PKG_CONFIG --modversion x265)"
    [[ "$x264_installed_version" =~ ^0\.165(\.|$) ]] || \
        die "Existing x264 prefix has unexpected version $x264_installed_version; preserving it for inspection."
    [[ "$x265_installed_version" == "$X265_VERSION" ]] || \
        die "Existing x265 prefix has unexpected version $x265_installed_version; preserving it for inspection."
    "$PKG_CONFIG" --static --exists x264 || die "Existing x264 pkg-config metadata is not usable."
    "$PKG_CONFIG" --static --exists x265 || die "Existing x265 pkg-config metadata is not usable."
    log "Reusing installed x264 $x264_installed_version and x265 $x265_installed_version from $PREFIX."
else
    if ((prefix_codec_files != 0)); then
        die "The prefix contains an incomplete x264/x265 installation; refusing to overwrite or delete it. Inspect $PREFIX manually."
    fi

    log "Building static x264 (8-bit, 4:2:0/4:2:2/4:4:4) for ${ARCH}."
    (
        cd "$X264_SRC"
        ./configure "${X264_ARGS[@]}"
        make -j"$(sysctl -n hw.ncpu)"
        make install
    ) 2>&1 | tee -a "$BUILD_LOG"

    log "Building static 8-bit x265 without standalone CLI for ${ARCH}."
    cmake -S "$X265_SRC/source" -B "$BUILD_DIR/x265-build" \
        "${X265_CMAKE_ARGS[@]}"
    cmake --build "$BUILD_DIR/x265-build" --parallel "$(sysctl -n hw.ncpu)"
    cmake --install "$BUILD_DIR/x265-build"
fi

[[ -s "$x264_pc" && -s "$x264_lib" && -s "$x265_pc" && -s "$x265_lib" ]] || \
    die "Static x264/x265 libraries and pkg-config files are missing from $PREFIX."
"$PKG_CONFIG" --static --exists x264 || die "pkg-config cannot resolve x264 with static dependencies."
"$PKG_CONFIG" --static --exists x265 || die "pkg-config cannot resolve x265 with static dependencies."
log "pkg-config x264: $($PKG_CONFIG --modversion x264); flags: $($PKG_CONFIG --static --cflags --libs x264)"
log "pkg-config x265: $($PKG_CONFIG --modversion x265); flags: $($PKG_CONFIG --static --cflags --libs x265)"

# FFmpeg configure arguments for macOS
CONFIGURE_ARGS=(
    "--prefix=$PREFIX"
    "--pkg-config=$PKG_CONFIG"
    "--arch=${FFMPEG_ARCH}"
    "--enable-gpl"
    "--enable-static"
    "--disable-shared"
    "--pkg-config-flags=--static"
    "--disable-autodetect"
    "--disable-network"
    "--disable-ffplay"
    "--disable-doc"
    "--disable-debug"
    "--enable-ffmpeg"
    "--enable-ffprobe"
    "--disable-encoders"
    "--enable-encoder=libx264"
    "--enable-encoder=libx265"
    "--enable-encoder=mpeg4"
    "--enable-encoder=aac"
    "--enable-libx264"
    "--enable-libx265"
    "--enable-decoder=rawvideo"
    "--disable-protocols"
    "--enable-protocol=file"
    "--enable-protocol=pipe"
    "--enable-demuxer=mov"
    "--enable-demuxer=avi"
    "--enable-demuxer=matroska"
    "--enable-demuxer=mpegps"
    "--disable-muxers"
    "--enable-muxer=mp4"
    "--enable-muxer=mov"
    "--enable-muxer=null"
    "--extra-cflags=-isysroot ${SDK_PATH} ${SDK_MIN_FLAG} ${ARCH_FLAG}"
    "--extra-ldflags=-isysroot ${SDK_PATH} ${SDK_MIN_FLAG} ${ARCH_FLAG} -Wl,-headerpad_max_install_names"
)
log "Configuring FFmpeg with static codec/FFmpeg archives and dynamic system runtime libraries for macOS ${ARCH}."
log "Built-in AAC encoding is retained for existing audio-export test fixtures."
(
    cd "$FFMPEG_SRC"
    ./configure "${CONFIGURE_ARGS[@]}"
    make -j"$(sysctl -n hw.ncpu)"
    make install DESTDIR="$BUILD_DIR/ffmpeg-install"
) 2>&1 | tee -a "$BUILD_LOG"

INSTALLED_BIN="$BUILD_DIR/ffmpeg-install$PREFIX/bin"
[[ -x "$INSTALLED_BIN/ffmpeg" ]] || die "FFmpeg executable was not installed."
[[ -x "$INSTALLED_BIN/ffprobe" ]] || die "FFprobe executable was not installed."
install -m 755 "$INSTALLED_BIN/ffmpeg" "$STAGE_DIR/ffmpeg"
install -m 755 "$INSTALLED_BIN/ffprobe" "$STAGE_DIR/ffprobe"

# Generate LICENSES.txt
{
    printf 'HexGlitcher Evolution bundled FFmpeg components\n'
    printf 'FFmpeg %s; x264 %s; x265 %s. GPL build; no --enable-nonfree.\n\n' \
        "$FFMPEG_VERSION" "$X264_REVISION" "$X265_VERSION ($X265_REVISION)"
    for license in \
        "$FFMPEG_SRC/COPYING.GPLv2" \
        "$X264_SRC/COPYING" \
        "$X265_SRC/COPYING"; do
        [[ -s "$license" ]] || die "Required license text is missing: $license"
        printf '\n\n===== %s =====\n' "$(basename "$(dirname "$license")")/$(basename "$license")"
        cat "$license"
    done
    printf '\n\nPatent notice: H.264 and HEVC implementations may be subject to patent claims. '
    printf 'This build does not establish patent clearance.\n'
} > "$STAGE_DIR/LICENSES.txt"

# Generate metadata
configure_json="$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "${CONFIGURE_ARGS[@]}")"
export x264_args_json="$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "${X264_ARGS[@]}")"
export x265_args_json="$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "${X265_CMAKE_ARGS[@]}")"
export configure_json FFMPEG_SHA256 X264_SHA256 X265_SHA256="$actual_x265_sha"
export FFMPEG_VERSION X264_REVISION X265_VERSION X265_REVISION
export FFMPEG_SIGNING_FINGERPRINT
export PROJECT_ROOT PREFIX STAGE_DIR
export SCRIPT_DIR
export CLANG_VERSION="$(clang --version | head -n 1)"
export CMAKE_VERSION="$(cmake --version | head -n 1)"
export NASM_VERSION="$(nasm --version)"
export PKG_CONFIG_VERSION="$("$PKG_CONFIG" --version)"
export GIT_VERSION="$(git --version)"
export CURL_VERSION="$(curl --version | head -n 1)"
export GPG_VERSION="$(gpg --version | head -n 1)"
export PYTHON_VERSION="$(python3 --version 2>&1)"
export SDK_PATH MACOSX_DEPLOYMENT_TARGET
export BUILD_DATE="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
export FFMPEG_SHA256 X264_SHA256 X265_SHA256
export ARCH

python3 - <<'PY'
import hashlib, json, os, pathlib, re, subprocess

stage = pathlib.Path(os.environ["STAGE_DIR"])
arch = os.environ["ARCH"]
def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

ffmpeg = stage / "ffmpeg"
ffprobe = stage / "ffprobe"
version = subprocess.run([str(ffmpeg), "-version"], check=True, text=True,
                         capture_output=True).stdout.splitlines()[0]
if not version.startswith("ffmpeg version " + os.environ["FFMPEG_VERSION"]):
    raise SystemExit("Unexpected FFmpeg build version: " + version)
buildconf = subprocess.run([str(ffmpeg), "-buildconf"], check=True, text=True,
                           capture_output=True).stdout
encoders = subprocess.run([str(ffmpeg), "-hide_banner", "-encoders"], check=True,
                          text=True, capture_output=True).stdout
required = ("libx264", "libx265", "mpeg4", "aac")
missing = [name for name in required
           if not re.search(r"^\s*\S{6}\s+" + re.escape(name) + r"\b", encoders, re.MULTILINE)]
if missing:
    raise SystemExit("Built FFmpeg is missing required encoders: " + ", ".join(missing))
if "--enable-nonfree" in buildconf.lower():
    raise SystemExit("Refusing a build containing --enable-nonfree")

def inspect_runtime_dependencies(binary):
    result = subprocess.run(["otool", "-L", str(binary)], text=True, capture_output=True, check=False)
    output = (result.stdout + result.stderr).strip()
    if "not found" in output.lower():
        raise SystemExit(f"Unresolved runtime dependency for {binary}:\n{output}")

    forbidden = (
        "libx264.", "libx265.",
        "libavcodec.", "libavformat.", "libavutil.",
        "libavfilter.", "libavdevice.", "libswresample.", "libswscale.", "libpostproc.",
    )
    dependencies = []
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        # Skip the binary's own first line (e.g. "/path/to/ffmpeg:")
        if line.endswith(":"):
            continue
        # otool -L format: "/path/to/lib.dylib (compatibility version X, current version Y)"
        parts = line.split()
        if not parts:
            continue
        dep_path = parts[0]
        dep_name = pathlib.Path(dep_path).name
        # Determine kind
        if dep_name.startswith("libSystem") or dep_name.startswith("libc++") \
           or dep_name.startswith("libobjc") or dep_name.startswith("libdyld") \
           or dep_name.startswith("libkernel") or "/usr/lib/" in dep_path \
           or "/System/Library/" in dep_path:
            kind = "shared-system-library"
            path = dep_path
        elif dep_path.startswith("@rpath/") or dep_path.startswith("@loader_path/") \
             or dep_path.startswith("@executable_path/"):
            kind = "shared-runtime"
            path = dep_path
        else:
            kind = "shared-runtime"
            path = dep_path

        candidates = [dep_name.lower()]
        if any(candidate == library or candidate.startswith(library)
               or library in candidate
               for candidate in candidates for library in forbidden):
            raise SystemExit(f"FFmpeg/x264/x265 must be embedded from static archives: {line}")
        dependencies.append({"name": dep_name, "path": path, "kind": kind})

    if not dependencies:
        raise SystemExit(f"No runtime dependencies were reported for {binary}:\n{output}")
    return output, dependencies

ffmpeg_otool_output, ffmpeg_dependencies = inspect_runtime_dependencies(ffmpeg)
ffprobe_otool_output, ffprobe_dependencies = inspect_runtime_dependencies(ffprobe)
print("FFmpeg runtime dependencies (otool -L):\n" + ffmpeg_otool_output)
print("FFprobe runtime dependencies (otool -L):\n" + ffprobe_otool_output)

# Architecture verification via file/lipo
def verify_architecture(binary):
    file_out = subprocess.run(["file", str(binary)], text=True, capture_output=True, check=True).stdout
    if arch == "arm64":
        if "arm64" not in file_out:
            raise SystemExit(f"{binary} is not arm64: {file_out.strip()}")
    elif arch == "x86_64":
        if "x86_64" not in file_out:
            raise SystemExit(f"{binary} is not x86_64: {file_out.strip()}")
    return file_out.strip()

ffmpeg_file_info = verify_architecture(ffmpeg)
ffprobe_file_info = verify_architecture(ffprobe)
print("FFmpeg file info:", ffmpeg_file_info)
print("FFprobe file info:", ffprobe_file_info)

metadata = {
    "target": f"macos-{arch}",
    "ffmpeg_version": os.environ["FFMPEG_VERSION"],
    "source": "Official FFmpeg release archive ffmpeg-9.1.tar.xz with verified detached PGP signature",
    "license": "GPL-2.0-or-later (FFmpeg GPL build with x264/x265)",
    "ffmpeg_revision": "n" + os.environ["FFMPEG_VERSION"],
    "ffmpeg_release_version_output": version,
    "ffmpeg_signing_key_fingerprint": os.environ["FFMPEG_SIGNING_FINGERPRINT"],
    "x264_revision": os.environ["X264_REVISION"],
    "x265_version": os.environ["X265_VERSION"],
    "x265_revision": os.environ["X265_REVISION"],
    "source_archive_sha256": {
        "ffmpeg-9.1.tar.xz": os.environ["FFMPEG_SHA256"],
        "x264-pinned-git-archive.tar.gz": os.environ["X264_SHA256"],
        "x265_4.3.tar.gz": os.environ["X265_SHA256"],
    },
    "configuration": {
        "ffmpeg_configure_args": json.loads(os.environ["configure_json"]),
        "x264_configure_args": json.loads(os.environ["x264_args_json"]),
        "x265_cmake_args": json.loads(os.environ["x265_args_json"]),
    },
    "buildconf_output": buildconf,
    "enabled_encoders": list(required),
    "linkage": "dynamic",
    "ffprobe_linkage": "dynamic",
    "linkage_model": "FFmpeg and codec static archives embedded; required macOS system frameworks/libraries dynamically linked",
    "required_macos_version": os.environ["MACOSX_DEPLOYMENT_TARGET"],
    "sdk_path": os.environ["SDK_PATH"],
    "architecture": arch,
    "runtime_dependencies": {
        "ffmpeg": ffmpeg_dependencies,
        "ffprobe": ffprobe_dependencies,
    },
    "otool_output": {
        "ffmpeg": ffmpeg_otool_output,
        "ffprobe": ffprobe_otool_output,
    },
    "toolchain": {
        name: os.environ[key] for name, key in (
            ("clang", "CLANG_VERSION"), ("cmake", "CMAKE_VERSION"), ("nasm", "NASM_VERSION"),
            ("pkg-config", "PKG_CONFIG_VERSION"), ("python3", "PYTHON_VERSION"),
            ("git", "GIT_VERSION"), ("curl", "CURL_VERSION"), ("gpg", "GPG_VERSION"),
        )
    },
    "build_host": {
        "os": "macOS",
        "os_version": os.environ.get("SW_VERS_PRODUCT_VERSION", ""),
        "architecture": arch,
        "sdk_path": os.environ["SDK_PATH"],
        "deployment_target": os.environ["MACOSX_DEPLOYMENT_TARGET"],
    },
    "build_date_utc": os.environ["BUILD_DATE"],
    "source_code_location": "packaging/builders/macos/work/sources (retain and distribute with this build)",
    "build_script_sha256": sha256(pathlib.Path(os.environ["SCRIPT_DIR"]) / "ffmpeg-build.sh"),
    "verify_script_sha256": sha256(pathlib.Path(os.environ["SCRIPT_DIR"]) / "verify.sh"),
    "ffmpeg_sha256": sha256(ffmpeg),
    "ffprobe_sha256": sha256(ffprobe),
    "nonfree_components": [],
}
(stage / "BUILD_INFO.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
PY

log "Running functional verification before publishing the artifacts."
bash "$SCRIPT_DIR/verify.sh" "$STAGE_DIR"

mkdir -p "$(dirname "$DEST_DIR")"
if [[ -e "$DEST_DIR" ]] && [[ -n "$(find "$DEST_DIR" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
    die "Output directory became non-empty during build; refusing to overwrite: $DEST_DIR"
fi
mkdir -p "$DEST_DIR"
for file in ffmpeg ffprobe LICENSES.txt BUILD_INFO.json; do
    [[ ! -e "$DEST_DIR/$file" ]] || die "Refusing to overwrite existing file: $DEST_DIR/$file"
    install -m 644 "$STAGE_DIR/$file" "$DEST_DIR/$file"
done
chmod 755 "$DEST_DIR/ffmpeg" "$DEST_DIR/ffprobe"

log "Build and verification succeeded. Artifacts staged at: $DEST_DIR"
log "Retain $SOURCE_DIR, this build script, logs, and build metadata for source correspondence/reproducibility."
