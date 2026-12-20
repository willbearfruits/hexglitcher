# HexGlitcher Evolution

**HexGlitcher Evolution** is an experimental fork of [HexGlitcher by willbearfruits](https://github.com/willbearfruits/hexglitcher), a desktop tool for image databending and controlled glitch art. This fork builds on the original layered editor with deterministic animation modes, a disk-backed animation preview, and per-parameter Evolution rules.

The project is intended for experimentation with glitch art, procedural image manipulation, and animation. It is an actively evolving project, not a finished production application.

![HexGlitcher Evolution main window](docs/assets/screenshot.png)

More example outputs: [`docs/assets/sample1.png`](docs/assets/sample1.png), [`docs/assets/sample2.png`](docs/assets/sample2.png), [`docs/assets/hero.png`](docs/assets/hero.png).

## Features

- **Image and video input.** Open images and supported video files. Video decoding uses OpenCV; supported codecs depend on the local OpenCV build.
- **Non-destructive editing.** Work with compositing layers, blend modes, opacity, and ordered effect stacks. Save editable `.glitch` projects.
- **Glitch effects.** The built-in library includes byte corruption and rearrangement, audio-style byte effects, file injection, PNG/JPEG operations, decoder reinterpretation, pixel sorting, channel operations, row/column displacement, and noise.
- **Presets.** Apply named Looks or generate a randomized stack with Surprise.
- **Animation modes.** Generate frames in Static, Random, or Evolution mode. Frames are index-addressable and deterministic for a fixed document and configuration, independent of request order.
- **Shared frame generation.** Preview and animation exporters use the same frame-sequence implementation, so the same settings produce matching frames.
- **Animation Preview.** Render a sequence in a worker, cache it on disk with a bounded 64 MiB in-memory LRU, then play, pause, stop, and scrub through cached frames.
- **Evolution Editor.** Define independent numeric trajectories for supported parameters on individual effect instances.
- **Export.** Save still images as PNG, JPEG, WebP, or TIFF. Export animations as GIF, a numbered PNG sequence, or MP4. GIF includes loop, dithering, and parameter-sweep options; PNG can include `animation.json` metadata. MP4 can include the source video's audio when exporting a video document.
- **Reproducibility.** Project seeds, operation identities, and animation rules are stored in `.glitch` projects. Existing projects without Evolution data remain loadable.

The app also supports byte-domain and pixel-domain effects. Byte effects operate on source data before decoding; pixel effects operate on decoded RGBA images. If corruption makes a format undecodable, the render pipeline can rasterize the source and retry the byte effects so the result remains visible.

## Animation modes

- **Static** keeps effect parameters fixed. For a still image, every generated frame is identical.
- **Random** derives repeatable per-frame values from the Base Seed, operation identity, and frame index. Existing effect-specific seeds remain part of the behavior.
- **Evolution** evaluates saved parameter rules at each frame's time. With no enabled rules, it leaves parameters unchanged.

The preview renders the sequence once to a temporary disk cache. Playback and scrubbing read cached frames rather than rendering them again. Preview settings and export settings are independent.

## Evolution Editor

Evolution rules are attached to a specific effect instance and numeric parameter. Each rule has **Min**, **Max**, **Speed**, **Behavior**, **Curve**, **Phase**, and **Enabled** settings. Supported behaviors are Ping Pong, Loop, and Random Smooth; supported curves are Linear, Sine, and Smooth. Rule trajectories are deterministic for the same project seed and rule settings, and can be evaluated directly at any frame.

### Current Evolution compatibility

Only parameters explicitly marked animatable in the effect metadata appear in the editor. The compatibility labels below match the classifications shown by the Animation Preview UI.

| Effect | Animatable parameters | Compatibility | Notes |
| --- | --- | --- | --- |
| Noise Overlay (`pixel.noise`) | `amount` | Excellent | A fixed seeded spatial noise field changes amplitude. |
| Channel Shift (`pixel.channel_shift`) | `shift_r`, `shift_g`, `shift_b` | Good | Deterministic offsets move in integer-pixel steps. |
| Row / Column Shift (`pixel.row_shift`) | `max_shift`, `rate` | Good | Random mode uses a smooth deterministic row/time field; shifts are quantized to pixels. |
| Pixel Sort (`pixel.sort`) | `low`, `high` | Limited | Threshold trajectories are independent; crossed values are swapped. Selected spans may change discretely. |
| Wrong-Width Decode (`decoder.wrong_width`) | `offset` | Limited | Width is intentionally fixed; byte offsets can change decoded layout. |
| Planar Misread (`decoder.planar`) | `shift` | Limited | Integer shifts can produce visible steps. |
| JPEG Quantize (`jpeg.quant_scale`) | `factor` | Limited | Quantization and decoded pixels may change in steps. |

Other effects and parameters do not currently expose Evolution controls. Their compatibility is reported as Unknown by the UI unless an explicit classification exists. Integer-valued parameters are rounded to integer steps; decoder effects can change abruptly between frames. See [`docs/evolution_engine.md`](docs/evolution_engine.md) for implementation and compatibility research details.

## Downloads

Current release: **HexGlitcher Evolution 3.1.0**.

Prebuilt standalone packages are attached to [GitHub Releases](https://github.com/angrlkwiiwkm/hexglitcher-evolution/releases). They bundle FFmpeg and FFprobe, so Python and a system FFmpeg installation are **not** required.

| Platform | Release asset | Contents |
| --- | --- | --- |
| Windows x86_64 | `HexGlitcher.exe` | Single-file standalone executable with embedded FFmpeg and FFprobe |
| Linux x86_64 | `HexGlitcher-x86_64.AppImage` | Single-file AppImage with embedded FFmpeg and FFprobe |
| Linux x86_64 | `HexGlitcher` | Standalone ELF executable with embedded FFmpeg and FFprobe |
| macOS arm64 (Apple Silicon) | `HexGlitcher-macOS-arm64.zip` | ZIP archive containing `HexGlitcher.app` with embedded FFmpeg and FFprobe |

The binary files are uploaded to GitHub Releases separately from the source tree; they are not committed to Git. Local staging for release uploads lives in `release-assets/` (ignored by Git).

### Verified build targets

| Platform | Architecture | Build status |
| --- | --- | --- |
| Windows | x86_64 | Built and tested: standalone `HexGlitcher.exe` with embedded FFmpeg/FFprobe |
| Linux | x86_64 | Built and tested on EndeavourOS with glibc 2.44: standalone ELF and AppImage with embedded FFmpeg/FFprobe |
| macOS | arm64 (Apple Silicon) | Built and tested on a real Mac: `HexGlitcher.app` with embedded FFmpeg/FFprobe (frozen self-test, GIF/PNG sequence/MP4 H.264/HEVC export) |

The macOS x86_64 (Intel) target is supported by the FFmpeg builder, but no release artifact has been built or verified for it.

## Installation

### Windows x86_64

1. Download `HexGlitcher.exe` from [Releases](https://github.com/angrlkwiiwkm/hexglitcher-evolution/releases).
2. Run it directly. No installer is required.
3. No Python or system FFmpeg installation is needed: FFmpeg and FFprobe are embedded in the executable.

The executable is not code-signed, so Windows SmartScreen may show a warning on first launch.

### Linux x86_64

AppImage:

```bash
chmod +x HexGlitcher-x86_64.AppImage
./HexGlitcher-x86_64.AppImage
```

If FUSE is unavailable on your system, extract and run instead:

```bash
chmod +x HexGlitcher-x86_64.AppImage
./HexGlitcher-x86_64.AppImage --appimage-extract
./squashfs-root/AppRun
```

Standalone ELF:

```bash
chmod +x HexGlitcher
./HexGlitcher
```

Both Linux artifacts include FFmpeg and FFprobe, so no system FFmpeg is required.

**Linux compatibility note:** the Linux build was produced and tested on **EndeavourOS with glibc 2.44**. The FFmpeg/FFprobe binaries are dynamically linked against the build host's system runtime libraries, and PyInstaller bundles FFmpeg/FFprobe but not glibc or those host libraries. Compatibility with other distributions or older glibc versions is **not guaranteed** and has not been tested. See [`packaging/builders/linux/README.md`](packaging/builders/linux/README.md) for details.

### macOS arm64 (Apple Silicon)

1. Download `HexGlitcher-macOS-arm64.zip` from [Releases](https://github.com/angrlkwiiwkm/hexglitcher-evolution/releases).
2. Unzip it and move `HexGlitcher.app` to Applications (or run it from the extracted folder).
3. Launch it from Finder or with `open HexGlitcher.app`.

FFmpeg and FFprobe are bundled inside the app (`HexGlitcher.app/Contents/Frameworks/ffmpeg/`); no Python, Homebrew FFmpeg, or other user-installed dependencies are needed.

The `.app` is **not code-signed or notarized** (no Developer ID). On first launch, macOS Gatekeeper may block it as being from an unidentified developer. To allow it:

```bash
xattr -cr /Applications/HexGlitcher.app
```

Then right-click the app and choose **Open**, or allow it in System Settings → Privacy & Security.

## Running from source (development)

The project metadata requires **Python 3.10 or later**; the packaging workflows use Python 3.12 (Windows) and Python 3.13 (macOS).

Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
hexglitcher
# Or open a file directly:
hexglitcher .\test_images\test.jpg
# Run from the source tree without installing the command:
$env:PYTHONPATH = "src"
python -m hexglitcher
```

Linux / macOS (bash):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
hexglitcher
# Or open a file directly:
hexglitcher test_images/test.jpg
# Run from the source tree without installing the command:
PYTHONPATH=src python -m hexglitcher
```

The required Python packages are declared in `pyproject.toml`; `requirements.txt` lists the runtime dependencies. The optional `perf` extra installs Numba for selected pixel-kernel acceleration:

```bash
python -m pip install -e ".[dev,perf]"
```

### MP4 export tools (source runs)

When running from source, MP4 export requires **FFmpeg and FFprobe** on `PATH` (or configured through `HEXGLITCHER_FFMPEG` and `HEXGLITCHER_FFPROBE`). The exporter checks available encoders and offers supported software codecs in Export Animation. If the executables are installed outside `PATH`, configure `HEXGLITCHER_FFMPEG` and `HEXGLITCHER_FFPROBE` with their executable paths before launching the app. Video input decoding also depends on the codecs available in the installed OpenCV build.

This does not apply to the packaged release builds: they embed FFmpeg and FFprobe and resolve them from inside the bundle.

## Building standalone releases from source

FFmpeg and FFprobe are built from pinned sources for each platform, then embedded into the application by `packaging/pyinstaller/hexglitcher.spec`. Per-platform FFmpeg package layout: `packaging/ffmpeg/<platform>-<arch>/` (`ffmpeg`, `ffprobe`, `LICENSES.txt`, `BUILD_INFO.json`). Those binary packages and the builder `work/` directories are not committed to Git.

### Windows x86_64

Requirements: Windows 10/11 x86_64, MSYS2 with the MinGW-w64 UCRT64 toolchain, PowerShell 5+/7+, Python 3.12.

```powershell
# 1. Build and verify the FFmpeg/FFprobe package (pinned FFmpeg 9.1, x264, x265)
powershell -ExecutionPolicy Bypass -File packaging\builders\windows\build.ps1

# 2. Install the app and PyInstaller, then build the standalone EXE
py -3.12 -m pip install --upgrade pip
py -3.12 -m pip install . pyinstaller
py -3.12 -m PyInstaller --noconfirm packaging\pyinstaller\hexglitcher.spec
```

Artifacts: `packaging/ffmpeg/windows-x86_64/` (FFmpeg package), `dist\HexGlitcher.exe` (standalone EXE with embedded FFmpeg/FFprobe).

Details: [`packaging/builders/windows/README.md`](packaging/builders/windows/README.md), `packaging/builders/windows/build.ps1`, `packaging/builders/windows/verify.ps1`.

### Linux x86_64

Requirements (EndeavourOS/Arch): `base-devel`, `coreutils`, `cmake`, `nasm`, `pkgconf`, `git`, `curl`, `gnupg`, `xz`, `python`, plus the Python app dependencies and PyInstaller.

```bash
# 1. Build and verify the FFmpeg/FFprobe package (native x86_64)
bash packaging/builders/linux/build.sh

# 2. Build the standalone ELF with PyInstaller
python3 -m pip install --upgrade pip
python3 -m pip install . pyinstaller
python3 -m PyInstaller --noconfirm packaging/pyinstaller/hexglitcher.spec
```

Outputs: `packaging/ffmpeg/linux-x86_64/` (FFmpeg package), `dist/HexGlitcher` (standalone ELF with embedded FFmpeg/FFprobe).

Details: [`packaging/builders/linux/README.md`](packaging/builders/linux/README.md) and `packaging/builders/linux/build.sh` / `verify.sh`.

**AppImage:** the repository does not currently contain an automated AppImage packaging script. The released `HexGlitcher-x86_64.AppImage` was produced outside the repository from the standalone ELF (placed in an AppDir with `AppRun`, desktop entry, and icon, then packaged as an AppImage). The `AppDir/` staging directory is local and not committed.

### macOS arm64 (Apple Silicon)

Requirements: Xcode Command Line Tools, Homebrew packages `pkg-config`, `gpg`, `python@3.13`, and the Python app dependencies (PySide6, numpy, Pillow, opencv-python, pyinstaller).

```bash
# 1. Build and verify the FFmpeg/FFprobe package, build HexGlitcher.app, and create the ZIP
bash packaging/builders/macos/build.sh

# Re-create only the ZIP from an existing dist/HexGlitcher.app (no FFmpeg/PyInstaller rebuild):
bash packaging/builders/macos/build.sh --zip-only
```

Outputs: `packaging/ffmpeg/macos-arm64/` (FFmpeg package), `dist/HexGlitcher.app` (standalone app bundle with embedded FFmpeg/FFprobe under `Contents/Frameworks/ffmpeg/`), `dist/HexGlitcher-macOS-arm64.zip`.

The builder detects the host architecture (`arm64` or `x86_64`) and builds natively; cross-compilation and universal2 are not supported. The `.app` is not signed or notarized. Details: [`packaging/builders/macos/README.md`](packaging/builders/macos/README.md).

### FFmpeg build metadata

- FFmpeg 9.1 source archive verified by detached PGP signature and SHA-256.
- x264 commit `0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee`, x265 4.3 (`e9b8812`).
- Builds are GPL (`libx264`, `libx265`, built-in `mpeg4`/AAC encoders), never `--enable-nonfree`.
- Each package records configuration flags, runtime dependencies, architecture, and executable SHA-256 in `BUILD_INFO.json`; license texts are collected in `LICENSES.txt`.

See [`packaging/ffmpeg/README.md`](packaging/ffmpeg/README.md) for the package input contract used by the PyInstaller spec.

## Basic workflow

1. Open an image or supported video file. For videos, the animation sequence samples source frames at the configured FPS and holds the last source frame if the sequence runs longer than the clip.
2. Duplicate the original layer, add effects from the Effects panel, then adjust the stack, blend mode, and opacity.
3. Toggle **Animation Preview** in the main toolbar.
4. Choose Static, Random, or Evolution, set the frame count/FPS/Base Seed, and click **Render Preview**. Use the integrated controls to play, pause, stop, or scrub the completed cache.
5. For Evolution, open **Evolution Editor** from the preview panel, add rules to supported effect parameters, and configure each trajectory.
6. Choose **Export Animation…** in the main toolbar. Select GIF, PNG Sequence, or MP4, configure its format-specific options, and choose the animation mode. Evolution export uses the rules saved in the current project.

Still-image export remains available through **Export**. Save and reopen a `.glitch` project to keep its layers, operation instances, source-image data, seeds, and Evolution rules editable. Video projects store a reference to the source file path rather than embedding the video.

## Known limitations

- Evolution is limited to the seven effects and parameters listed above; it does not animate every operation or categorical setting.
- GIF frame delays use centiseconds, so the UI limits export to 50 FPS for exact timing.
- Preview caches use temporary disk space for the rendered sequence. Long or high-resolution animations can take time and disk space to render/export.
- Cancellation is checked between frames; an effect already executing must finish before cancellation takes effect.
- MP4 requires compatible FFmpeg/FFprobe executables and a usable encoder. Codec availability varies by installation. Packaged release builds embed FFmpeg/FFprobe; source runs require them on `PATH` or via environment overrides.
- `.glitch` projects embed image sources but reference video sources by file path; keep those video files available when reopening a project.
- **Linux:** the release artifacts were built and tested on EndeavourOS with glibc 2.44. They dynamically link system runtime libraries and are not guaranteed to run on other distributions or older glibc versions.
- **macOS:** only the arm64 (Apple Silicon) target has a verified release artifact. The `.app` is unsigned and not notarized; Gatekeeper may require manual approval on first launch.
- **Windows:** the standalone `.exe` is not code-signed, so SmartScreen may warn on first launch.
- Flatpak packaging files are present in `packaging/flatpak/`, but Flatpak builds have not been tested and the application ID is provisional.

## Project status

This is an experimental, actively evolving fork. Animation and Evolution support are implemented, but effect compatibility varies and may be refined as the project develops. Packaging and installation should be validated on the target machine before relying on them.

## Credits and license

HexGlitcher Evolution builds on [HexGlitcher](https://github.com/willbearfruits/hexglitcher) by **willbearfruits**. The upstream project and its author are credited here; this repository retains the existing [GNU General Public License](LICENSE) and copyright notices. The project metadata identifies the license as **GPL-3.0-or-later**. No new or alternative license is introduced by this fork.

Third-party components:

- **FFmpeg / FFprobe** — built from pinned sources with GPL components (`libx264`, `libx265`); license texts and build information are bundled in each release (`licenses/ffmpeg/LICENSES.txt`, `licenses/ffmpeg/BUILD_INFO.json`) and in `packaging/ffmpeg/<target>/` for source builds.
- **x264** (GPL-2.0-or-later) and **x265** (GPL-2.0-or-later) — statically linked into the FFmpeg binaries.
- **PySide6 / Qt** (LGPL-3.0), **numpy** (BSD-3-Clause), **Pillow** (HPND), **OpenCV** (Apache-2.0) — Python runtime dependencies declared in `pyproject.toml`.
- **PyInstaller** (GPL-2.0-or-later with bootloader exception) — used to build the standalone bundles.

The project has not undergone a legal compliance review; codec patent obligations and GPL corresponding-source distribution requirements for released binaries remain the responsibility of the distributor.

See [`CHANGELOG.md`](CHANGELOG.md) for a summary of the Evolution additions and [`docs/animation_preview.md`](docs/animation_preview.md) for more detail about preview and export behavior. Publication notes (Flatpak identity, version metadata) are in [`docs/repository-preparation.md`](docs/repository-preparation.md).

## Development and tests

Install the development extra as shown above, then run the test suite from the repository root:

```bash
PYTHONPATH=src python -m pytest -q
```

The core animation and Evolution modules can be tested without opening the GUI. Qt UI tests use the offscreen platform when run in CI or a headless environment (`QT_QPA_PLATFORM=offscreen`).
