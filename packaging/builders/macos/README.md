# macOS Standalone Build for HexGlitcher Evolution

This directory contains the native macOS FFmpeg/PyInstaller build system for
HexGlitcher Evolution. It produces a self-contained `HexGlitcher.app` bundle
with embedded FFmpeg/FFprobe, plus a ZIP archive for distribution.

## Directory structure

```text
packaging/builders/macos/
├── build.sh          # Main orchestration script (run this)
├── ffmpeg-build.sh   # Native macOS FFmpeg/FFprobe builder
├── verify.sh         # FFmpeg/FFprobe verifier (otool -L, architecture, licenses)
├── app-build.sh      # PyInstaller .app builder + ZIP packager
└── README.md         # This file
```

## Supported targets

| Target directory | Architecture | Mac |
|------------------|--------------|-----|
| `macos-arm64` | arm64 | Apple Silicon (M1, M2, M3, …) |
| `macos-x86_64` | x86_64 | Intel Mac |

The builder detects the host architecture automatically (`uname -m`) and builds
natively for it. Cross-compilation is **not** supported.

## Prerequisites

Install these on your Mac before running the build:

```bash
# 1. Xcode Command Line Tools (required for clang, make, headers, SDK)
xcode-select --install

# 2. Homebrew (optional but recommended for pkg-config, gpg, etc.)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

# 3. Build tools via Homebrew
brew install --no-quarantine pkg-config gpg python@3.13

# 4. Python project dependencies
python3 -m pip install --upgrade pip
python3 -m pip install PySide6 numpy Pillow opencv-python pyinstaller pytest pytest-qt
```

Alternatively, create a dedicated virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install PySide6 numpy Pillow opencv-python pyinstaller pytest pytest-qt
```

## Running the build

From the project root:

```bash
bash packaging/builders/macos/build.sh
```

The script performs these stages:

1. **FFmpeg build** — downloads and verifies FFmpeg 9.1 source (PGP signature +
   SHA-256), builds static x264/x265, configures and builds FFmpeg with
   `libx264`, `libx265`, `mpeg4`, `aac` encoders, verifies with `otool -L` and
   `file`, generates `BUILD_INFO.json` and `LICENSES.txt`.
2. **FFmpeg verification** — functional smoke tests (RGBA pipe encoding,
   MP4/MOV muxing, AAC copy, FFprobe metadata), architecture check, dependency
   inventory check, SHA-256 check.
3. **PyInstaller .app build** — builds `HexGlitcher.app` with bundled FFmpeg,
   converts `icon.png` to `icon.icns` if needed.
4. **ZIP packaging** — creates `HexGlitcher-macOS-<arch>.zip` preserving the
   `.app` bundle structure.

## Outputs

| Path | Description |
|------|-------------|
| `dist/HexGlitcher.app` | Standalone macOS application bundle |
| `dist/HexGlitcher-macOS-<arch>.zip` | Distribution ZIP archive |
| `packaging/ffmpeg/macos-<arch>/` | FFmpeg/FFprobe binaries + metadata |
| `packaging/builders/macos/work/` | Build logs, sources, intermediate artifacts |

The `.app` bundle embeds FFmpeg/FFprobe under `Contents/Frameworks/ffmpeg/`
(with `Contents/Resources/ffmpeg/` cross-linked copies), licenses under
`Contents/Resources/licenses/ffmpeg/` and `Contents/Resources/licenses/LICENSE`,
and requires no system FFmpeg, Python, or user-installed dependencies.

## Running the app

### Direct launch
```bash
./dist/HexGlitcher.app/Contents/MacOS/HexGlitcher
```

### Via Finder
Double-click `dist/HexGlitcher.app`.

### Unsigned app and Gatekeeper
The local build is **not code-signed** (no Developer ID). On first launch,
macOS Gatekeeper may block it with “unidentified developer”. To bypass:

```bash
xattr -cr dist/HexGlitcher.app
# Then right-click the .app and choose Open, or use:
spctl --add dist/HexGlitcher.app
```

For distribution, sign with a Developer ID and notarize via Apple's
notarization service. This builder does not perform signing or notarization
automatically.

## Re-running

Re-running `build.sh` without `--clean` reuses verified source archives and
the x264/x265 prefix. It rebuilds transient build products (`build/`,
`stage-macos-<arch>/`) but never touches `packaging/ffmpeg/macos-<arch>/`
if it already contains artifacts (the builder refuses to overwrite a
non-empty output directory).

To force a full rebuild of transient products:

```bash
bash packaging/builders/macos/build.sh --clean
```

To re-create and validate the ZIP archive from an existing `dist/HexGlitcher.app`
without re-running the FFmpeg build or PyInstaller:

```bash
bash packaging/builders/macos/build.sh --zip-only
```

The ZIP is likewise re-created and validated by `create_zip()` inside
`app-build.sh`. The validation checks archive integrity (`unzip -t`) and the
presence of `Contents/Info.plist`, `Contents/MacOS/HexGlitcher`,
`Contents/Frameworks/ffmpeg/ffmpeg`, `Contents/Frameworks/ffmpeg/ffprobe`,
`LICENSES.txt`, and `BUILD_INFO.json`.

## Architecture notes

### Apple Silicon (arm64)
Builds natively on M1/M2/M3 Macs. The resulting `.app` runs on Apple Silicon
Macs and on Intel Macs via Rosetta 2 (if installed).

### Intel (x86_64)
Builds natively on Intel Macs. The resulting `.app` does **not** run on
Apple Silicon without Rosetta 2.

### Universal2
Not implemented. Add `--arch=universal2` support to `ffmpeg-build.sh` and
`app-build.sh` if needed later.

## FFmpeg package layout

`packaging/ffmpeg/macos-<arch>/` contains:

- `ffmpeg` — executable (755)
- `ffprobe` — executable (755)
- `LICENSES.txt` — GPL + x264 + x265 license texts
- `BUILD_INFO.json` — build metadata (version, configuration, dependencies,
  architecture, SHA-256 hashes, SDK path, deployment target)

These four files are consumed by `packaging/pyinstaller/hexglitcher.spec`.

## Troubleshooting

| Problem | Solution |
|---------|----------|
| `xcrun: error: invalid active developer path` | Run `xcode-select --install` |
| `pkg-config: command not found` | `brew install pkg-config` |
| `gpg: key not found` | Ensure internet access to fetch `ffmpeg-devel.asc` |
| `iconutil: failed` | Ensure `icon.png` exists and is a valid PNG |
| Gatekeeper blocks unsigned app | `xattr -cr dist/HexGlitcher.app` then right-click → Open |
| `otool -L` shows missing libs | Check `MACOSX_DEPLOYMENT_TARGET` matches your macOS version |

## Verification status

The macOS arm64 builder was run end-to-end on a real Apple Silicon Mac with
Python 3.13:

- PyInstaller EXE, COLLECT, and BUNDLE stages: PASS
- `dist/HexGlitcher.app` creation and bundled FFmpeg/FFprobe checks: PASS
- Launch from Finder: PASS
- Frozen self-test (`--self-test`): PASS
- GIF, PNG sequence, MP4 H.264 (`libx264`), and MP4 HEVC (`libx265`) exports: PASS
- Bundled FFmpeg/FFprobe are resolved from
  `HexGlitcher.app/Contents/Frameworks/ffmpeg/` with `HEXGLITCHER_FFMPEG` /
  `HEXGLITCHER_FFPROBE` unset and `PATH=/usr/bin:/bin`.

The macOS x86_64 (Intel) target has not been built or verified. Cross-compilation
and universal2 are not implemented.
