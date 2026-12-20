# FFmpeg packaging inputs

No FFmpeg executable is committed to this source tree. Release builders must
provide the matching `ffmpeg` and `ffprobe` pair in
`<platform>-<architecture>/` below this directory, or set
`HEXGLITCHER_FFMPEG` and `HEXGLITCHER_FFPROBE` to explicit paths. The supported
release targets are:

| Target directory | Required architecture |
| --- | --- |
| `windows-x86_64` | Windows x86_64 |
| `macos-arm64` | macOS Apple Silicon |
| `macos-x86_64` | macOS Intel |
| `linux-x86_64` | Linux x86_64 |

Each target must also provide `LICENSES.txt` and `BUILD_INFO.json` alongside the
binaries. The PyInstaller spec fails closed if any input is missing, the target
does not match the host architecture, or either SHA-256 differs. Build metadata
must identify the exact FFmpeg version, pinned source archive/revision,
configuration flags, license, corresponding source location, architecture,
linkage model, and SHA-256 of both executables. Linux may use dynamic system
runtime libraries when `BUILD_INFO.json` records the runtime dependency list;
this does not make the executable portable across distributions. Windows and
macOS builds must follow their explicitly verified linkage model.
`LICENSES.txt`
must include FFmpeg's applicable license text and notices for every enabled
third-party library, plus source-code offer or source archive details required
by those licenses.

## Source and licensing gate

FFmpeg upstream publishes source, not official executable distributions. Its
default license is LGPL-2.1-or-later; enabling GPL components changes the
FFmpeg build license to GPL-2.0-or-later. Nonfree components must not be used.
See [FFmpeg's licensing guidance](https://ffmpeg.org/legal.html) and the
[official source releases](https://ffmpeg.org/download.html).

The application currently prefers `libx264` when an FFmpeg build provides it,
then falls back to other usable encoders. A release must preserve this tested
encoder behavior or record and review any difference before changing the
distribution. Do not copy binaries from an unpinned rolling URL. Pin the source
revision and verify signatures/checksums; keep the exact build recipe and
corresponding source available with each release. The platform-specific binary
sets have not yet been selected or legally reviewed, so release builds remain
blocked until these inputs are supplied and reviewed.

## Local development

For MP4 export in a source checkout, install FFmpeg with FFprobe or set the two
environment variables above. `HEXGLITCHER_FFPROBE` may be omitted when
`ffprobe` is beside the configured `HEXGLITCHER_FFMPEG`. These overrides never
trigger downloads. Development falls back to `PATH`; packaged builds search
their bundled `ffmpeg/` directory first.
