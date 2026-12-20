#!/usr/bin/env bash
# Functional smoke tests for the staged native Linux FFmpeg/FFprobe pair.
set -Eeuo pipefail
IFS=$'\n\t'

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/../../.." && pwd -P)"
BIN_DIR="${1:-$PROJECT_ROOT/packaging/ffmpeg/linux-x86_64}"
BIN_DIR="$(cd -- "$BIN_DIR" && pwd -P)"
FFMPEG="$BIN_DIR/ffmpeg"
FFPROBE="$BIN_DIR/ffprobe"
INFO="$BIN_DIR/BUILD_INFO.json"

die() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
pass() { printf 'PASS: %s\n' "$*"; }

[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] || die "Run verification on native Linux x86_64."
[[ -x "$FFMPEG" ]] || die "Missing executable: $FFMPEG"
[[ -x "$FFPROBE" ]] || die "Missing executable: $FFPROBE"
[[ -s "$INFO" ]] || die "Missing build metadata: $INFO"
command -v python3 >/dev/null 2>&1 || die "python3 is required for verification fixtures."
command -v sha256sum >/dev/null 2>&1 || die "sha256sum is required."
command -v ldd >/dev/null 2>&1 || die "ldd is required."

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/hexglitcher-ffmpeg-verify.XXXXXXXX")"
[[ -n "$TMP_DIR" && -d "$TMP_DIR" && "$TMP_DIR" == "${TMPDIR:-/tmp}/hexglitcher-ffmpeg-verify."* ]] || die "Unsafe temporary directory."
cleanup() { rm -rf -- "$TMP_DIR"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

"$FFMPEG" -version
"$FFPROBE" -version
"$FFMPEG" -buildconf

encoder_list="$TMP_DIR/encoders.txt"
"$FFMPEG" -hide_banner -encoders > "$encoder_list"
for encoder in libx264 libx265 mpeg4 aac; do
    grep -Eq "[[:space:]]${encoder}[[:space:]]" "$encoder_list" || die "Encoder missing: $encoder"
    pass "encoder available: $encoder"
done

# Generate deterministic RGBA input with Python, pipe it into FFmpeg exactly
# as HexGlitcher does, and assert that the encoded stream is truly yuv444p.
make_rgba() {
    python3 - "$1" <<'PY'
import sys
width = height = 64
frames = int(sys.argv[1])
frame = bytearray(width * height * 4)
for y in range(height):
    for x in range(width):
        pos = (y * width + x) * 4
        frame[pos:pos + 4] = bytes((x * 3 % 256, y * 5 % 256, (x + y) % 256, 255))
sys.stdout.buffer.write(frame * frames)
PY
}

probe_video() {
    local file="$1" expected_frames="$2" expected_pix_fmt="$3"
    "$FFPROBE" -v error -count_frames -show_streams -show_format -of json "$file" > "$TMP_DIR/probe.json"
    python3 - "$TMP_DIR/probe.json" "$expected_frames" "$expected_pix_fmt" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
video = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"), None)
if video is None:
    raise SystemExit("FFprobe found no video stream")
if int(video.get("nb_read_frames", -1)) != int(sys.argv[2]):
    raise SystemExit(f"wrong frame count: {video.get('nb_read_frames')}")
if video.get("pix_fmt") != sys.argv[3]:
    raise SystemExit(f"wrong pixel format: {video.get('pix_fmt')} (expected {sys.argv[3]})")
if not data.get("format", {}).get("format_name"):
    raise SystemExit("FFprobe did not report format metadata")
PY
}

for encoder in libx264 libx265 mpeg4; do
    log_file="$TMP_DIR/${encoder}.log"
    expected_pix_fmt=yuv444p
    if [[ "$encoder" == mpeg4 ]]; then
        # FFmpeg 9.1's built-in MPEG-4 Part 2 encoder advertises YUV420P only.
        expected_pix_fmt=yuv420p
    fi
    if ! make_rgba 2 | "$FFMPEG" -hide_banner -loglevel error -y \
        -f rawvideo -pix_fmt rgba -s 64x64 -r 2 -i pipe:0 -frames:v 2 \
        -c:v "$encoder" -pix_fmt "$expected_pix_fmt" -f null - 2>"$log_file"; then
        cat "$log_file" >&2
        die "$encoder failed RGBA-to-$expected_pix_fmt encoding."
    fi
    pass "$encoder accepts RGBA pipe input and produces $expected_pix_fmt in the null smoke test"

    for muxer in mp4 mov; do
        output="$TMP_DIR/${encoder}.${muxer}"
        if ! make_rgba 2 | "$FFMPEG" -hide_banner -loglevel error -y \
            -f rawvideo -pix_fmt rgba -s 64x64 -r 2 -i pipe:0 -frames:v 2 \
            -c:v "$encoder" -pix_fmt "$expected_pix_fmt" -movflags +faststart \
            -f "$muxer" "$output" 2>"$log_file"; then
            cat "$log_file" >&2
            die "$encoder could not write $muxer output."
        fi
        probe_video "$output" 2 "$expected_pix_fmt" || die "FFprobe checks failed for $encoder/$muxer output."
        pass "$encoder $muxer output and FFprobe frame/format inspection"
    done
done

# Build an AAC source container, then copy its audio stream into video output.
# This mirrors the application mapping/copy workflow without audio re-encoding.
"$FFMPEG" -hide_banner -loglevel error -y -f lavfi -i 'sine=frequency=440:duration=1' \
    -c:a aac -b:a 64k "$TMP_DIR/source-audio.mov"
make_rgba 2 | "$FFMPEG" -hide_banner -loglevel error -y \
    -f rawvideo -pix_fmt rgba -s 64x64 -r 2 -i pipe:0 \
    -i "$TMP_DIR/source-audio.mov" -map 0:v:0 -map '1:a:0?' \
    -c:v libx264 -pix_fmt yuv444p -frames:v 2 -c:a copy -movflags +faststart \
    -f mp4 "$TMP_DIR/audio-copy.mp4"
"$FFPROBE" -v error -select_streams a:0 -show_entries stream=codec_type,codec_name \
    -of json "$TMP_DIR/audio-copy.mp4" > "$TMP_DIR/audio.json"
python3 - "$TMP_DIR/audio.json" <<'PY'
import json, sys
streams = json.load(open(sys.argv[1], encoding="utf-8")).get("streams", [])
if not streams or streams[0].get("codec_type") != "audio" or streams[0].get("codec_name") != "aac":
    raise SystemExit(f"AAC audio stream not copied correctly: {streams!r}")
PY
probe_video "$TMP_DIR/audio-copy.mp4" 2 yuv444p || die "Output verification failed after audio copy."
pass "AAC source audio copied into MP4 and detected by FFprobe"

# Exercise the exact application audio-presence query.
audio_detect="$($FFPROBE -v error -select_streams a:0 -show_entries stream=codec_type -of csv=p=0 "$TMP_DIR/audio-copy.mp4")"
[[ "$audio_detect" == audio ]] || die "Application-style audio stream detection returned '$audio_detect'."
pass "application-style FFprobe audio detection"

python3 - "$INFO" "$FFMPEG" "$FFPROBE" <<'PY'
import hashlib
import json
import pathlib
import re
import subprocess
import sys

info_path = pathlib.Path(sys.argv[1])
bin_dir = info_path.parent
ffmpeg = pathlib.Path(sys.argv[2])
ffprobe = pathlib.Path(sys.argv[3])
info = json.loads(info_path.read_text(encoding="utf-8"))

system_roots = ("/usr/lib/", "/usr/lib64/", "/lib/", "/lib64/")
forbidden = (
    "libx264.so", "libx265.so",
    "libavcodec.so", "libavformat.so", "libavutil.so",
    "libavfilter.so", "libavdevice.so", "libswresample.so", "libswscale.so", "libpostproc.so",
)
required_encoders = ("libx264", "libx265", "mpeg4", "aac")


def fail(message):
    raise SystemExit(message)


def require_text(key):
    value = info.get(key)
    if not isinstance(value, str) or not value.strip():
        fail(f"BUILD_INFO.json must contain a non-empty {key!r}.")
    return value


def configuration_text():
    raw = info.get("configuration")
    if isinstance(raw, str) and raw.strip():
        return raw
    if isinstance(raw, dict):
        args = raw.get("ffmpeg_configure_args")
        if (isinstance(args, list) and args
                and all(isinstance(arg, str) and arg.strip() for arg in args)):
            return " ".join(args)
    fail("BUILD_INFO.json configuration must be a string or an object "
         "with a non-empty ffmpeg_configure_args list.")


if info.get("target") != "linux-x86_64":
    fail(f"BUILD_INFO.json target must be 'linux-x86_64', got {info.get('target')!r}.")
build_host = info.get("build_host")
if not isinstance(build_host, dict):
    fail("BUILD_INFO.json must contain a build_host object.")
architecture = build_host.get("architecture")
if not isinstance(architecture, str) or architecture.strip().lower() != "x86_64":
    fail(f"BUILD_INFO.json build_host.architecture must be 'x86_64', got {architecture!r}.")
ffmpeg_version = require_text("ffmpeg_version")
for key in ("source", "license", "source_code_location"):
    require_text(key)
configuration = configuration_text()
if "--enable-nonfree" in configuration.lower():
    fail("BUILD_INFO.json configuration contains --enable-nonfree.")
if "--enable-nonfree" in str(info.get("buildconf_output", "")).lower():
    fail("BUILD_INFO.json buildconf_output contains --enable-nonfree.")
if info.get("nonfree_components"):
    fail("BUILD_INFO.json declares nonfree components.")

encoders = info.get("enabled_encoders")
if not isinstance(encoders, list) or any(name not in encoders for name in required_encoders):
    fail(f"BUILD_INFO.json enabled_encoders must include {', '.join(required_encoders)}.")

source_hashes = info.get("source_archive_sha256")
if not isinstance(source_hashes, dict) or not source_hashes:
    fail("BUILD_INFO.json must record source_archive_sha256 values.")
for name, digest in source_hashes.items():
    if (not isinstance(name, str) or not name.strip()
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest)):
        fail(f"Invalid source archive hash entry: {name!r}: {digest!r}.")
for key in ("ffmpeg_sha256", "ffprobe_sha256"):
    if not re.fullmatch(r"[0-9a-fA-F]{64}", str(info.get(key, ""))):
        fail(f"BUILD_INFO.json must contain a SHA-256 in {key!r}.")

# Runtime dependency metadata must be present for both tools before we inspect
# any binary, so a missing key fails early with a clear message.
expected = info.get("runtime_dependencies")
if not isinstance(expected, dict):
    fail("BUILD_INFO.json runtime_dependencies must be an object.")
for key in ("ffmpeg", "ffprobe"):
    if key not in expected:
        fail(f"BUILD_INFO.json runtime_dependencies is missing the {key!r} entry.")
    if not isinstance(expected[key], list) or not expected[key]:
        fail(f"BUILD_INFO.json runtime_dependencies[{key!r}] must be a non-empty list.")

glibc_versions = info.get("required_glibc_versions")
if glibc_versions is not None:
    if not isinstance(glibc_versions, dict):
        fail("BUILD_INFO.json required_glibc_versions must be an object.")
    for tool in ("ffmpeg", "ffprobe"):
        version = glibc_versions.get(tool)
        if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", version):
            fail(f"Invalid required_glibc_versions entry for {tool}: {version!r}.")

licenses = bin_dir / "LICENSES.txt"
if not licenses.is_file() or licenses.stat().st_size == 0:
    fail(f"Missing or empty license notice: {licenses}")
license_text = licenses.read_text(encoding="utf-8", errors="replace")
for marker in ("COPYING.GPLv2", "x264", "x265", "Patent notice"):
    if marker not in license_text:
        fail(f"LICENSES.txt does not contain expected marker: {marker!r}")
print("PASS: BUILD_INFO.json metadata and LICENSES.txt are complete")


def normalize(dep):
    if not isinstance(dep, dict):
        fail(f"Runtime dependency entry is not an object: {dep!r}")
    name = str(dep.get("name") or "").strip()
    kind = str(dep.get("kind") or "").strip()
    if not name or not kind:
        fail(f"Runtime dependency entry lacks name/kind: {dep!r}")
    # ldd may report the dynamic loader as "name => /path (addr)" or as
    # "/path (addr)"; both forms must normalize to the same inventory entry.
    if name.startswith("ld-linux") or name.startswith("ld-musl") or kind == "system-loader":
        kind = "system-loader"
        if "/" in name:
            name = pathlib.Path(name).name
    return name, kind


def check_recorded_path(dep):
    path = dep.get("path")
    if path is None:
        return
    if not isinstance(path, str) or not path.strip():
        fail(f"Recorded dependency path is invalid: {dep!r}")
    resolved = str(pathlib.Path(path).resolve())
    if not (path.startswith(system_roots) or resolved.startswith(system_roots)):
        fail(f"Recorded dependency path is outside standard system roots: {dep!r}")


for key, binary in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)):
    version_result = subprocess.run([str(binary), "-version"], text=True,
                                    capture_output=True, check=False)
    if version_result.returncode != 0:
        fail(f"{binary.name} -version failed: {version_result.stderr[-500:]}")
    first_line = (version_result.stdout.splitlines() or [""])[0]
    if not first_line.startswith(f"{key} version {ffmpeg_version}"):
        fail(f"Unexpected {binary.name} version output: {first_line!r}")
    if key == "ffmpeg":
        recorded_version = info.get("ffmpeg_release_version_output")
        if (isinstance(recorded_version, str) and recorded_version.strip()
                and recorded_version.strip() != first_line):
            fail(f"BUILD_INFO.json ffmpeg_release_version_output {recorded_version!r} "
                 f"does not match actual ffmpeg output {first_line!r}")

    # BUILD_INFO.json records FFmpeg linkage as "linkage" and FFprobe linkage
    # as "ffprobe_linkage" (the same names used by the Windows builder).
    linkage = info.get("linkage") if key == "ffmpeg" else info.get("ffprobe_linkage")
    if linkage != "dynamic":
        fail(f"BUILD_INFO.json records {key} linkage as {linkage!r}; expected 'dynamic'.")

    result = subprocess.run(["ldd", str(binary)], text=True, capture_output=True, check=False)
    output = (result.stdout + result.stderr).strip()
    print(f"Runtime dependencies for {binary.name} (ldd):\n{output}")
    if "not found" in output or "not a dynamic executable" in output.lower() or "statically linked" in output.lower():
        fail(f"Expected a dynamically linked executable with all dependencies resolved: {binary}")

    dependencies = []
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        if "=>" in line:
            name, rhs = (part.strip() for part in line.split("=>", 1))
            path = rhs.split()[0]
            if path == "not":
                fail(f"Unresolved runtime dependency: {line}")
            item = {"name": name, "path": path, "kind": "shared-system-library"}
        elif line.startswith("linux-vdso"):
            item = {"name": line.split()[0], "path": None, "kind": "kernel-provided"}
        elif line.startswith("/"):
            path = line.split()[0]
            item = {"name": pathlib.Path(path).name, "path": path, "kind": "system-loader"}
        else:
            fail(f"Could not parse ldd dependency: {line}")

        candidates = [item["name"].lower()]
        if item["path"] is not None:
            candidates.append(pathlib.Path(item["path"]).name.lower())
        if any(candidate == library or candidate.startswith(library + ".")
               or library in candidate
               for candidate in candidates for library in forbidden):
            fail(f"FFmpeg/x264/x265 must be embedded from static archives: {item}")
        if item["path"] is not None:
            resolved = str(pathlib.Path(item["path"]).resolve())
            if not resolved.startswith(system_roots):
                fail(f"Dependency is outside standard Linux system library paths: {item}")
            item["path"] = resolved
        dependencies.append(item)

    if not any(item["path"] is not None for item in dependencies):
        fail(f"No dynamic runtime dependencies found for {binary}")

    expected_deps = expected.get(key)
    if not isinstance(expected_deps, list) or not expected_deps:
        fail(f"BUILD_INFO.json is missing runtime dependency metadata for {key}")
    for dep in expected_deps:
        check_recorded_path(dep)

    # Compare the dependency inventory (soname + kind), not absolute resolved
    # paths: glibc updates legitimately change symlink targets such as
    # libm.so.6 -> libm-2.4x.so while the required library set stays identical.
    actual_pairs = sorted(normalize(dep) for dep in dependencies)
    expected_pairs = sorted(normalize(dep) for dep in expected_deps)
    if actual_pairs != expected_pairs:
        fail(
            f"{binary.name} dependency inventory does not match BUILD_INFO.json.\n"
            f"Expected (name, kind): {expected_pairs}\n"
            f"Actual (name, kind):   {actual_pairs}"
        )
    print(f"PASS: {key} has the recorded system dependency inventory")

    hasher = hashlib.sha256()
    with binary.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    digest = hasher.hexdigest()
    if digest.lower() != str(info.get(f"{key}_sha256", "")).lower():
        fail(f"SHA-256 mismatch for {binary.name}: {digest}")
    print(f"PASS: {key} SHA-256 matches BUILD_INFO.json")
PY

printf '\nAll Linux FFmpeg verification checks passed. Temporary test files will now be removed.\n'
