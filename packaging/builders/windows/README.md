# Native Windows FFmpeg build

This builder produces a native Windows x86_64 `ffmpeg.exe`/`ffprobe.exe` pair for
HexGlitcher Evolution. It must be run on Windows x86_64.

## Chosen toolchain: MSYS2 + MinGW-w64 UCRT64

**Selected:** MSYS2 with the MinGW-w64 UCRT64 GCC toolchain (`ucrt64`).

**Why this toolchain:**
- FFmpeg, x264, and x265 officially support MinGW-w64/GCC builds on Windows; FFmpeg's configure flow is native to this environment.
- x264 uses autotools/configure (awkward with pure MSVC). x265 uses CMake and builds cleanly with MinGW.
- MSYS2 provides the required native tools (bash/make/pkg-config/nasm/cmake) without cross-compilation.
- UCRT64 is the modern MSYS2 default runtime for Windows 10+ and avoids the legacy MSVCRT target.
- The build remains source-based and pinned (FFmpeg/x264/x265 source versions/checksums are fixed by the script), which matches the project's reproducibility requirement.

**Why not the alternatives:**
- **MSVC + MSYS2 configure**: possible for FFmpeg but more fragile for x264/x265/pkg-config integration; higher maintenance risk for little benefit.
- **Pure CMake/MSVC-only**: x264 does not have a supported native MSVC configure path equivalent to the upstream build used here.
- **vcpkg/prebuilt binaries**: convenient but conflicts with the requirement to build from pinned sources and to control FFmpeg configure flags/licenses exactly.
- **Cross-compiling from Linux (mingw-w64)**: not a native Windows builder.

**Important runtime note:** the FFmpeg/x264/x265 code is linked as intended by this build, but the resulting `.exe` files may still depend on MinGW/UCRT runtime DLLs (for example `libwinpthread-1.dll`, `libstdc++-6.dll`, `libgcc_s_seh-1.dll`, or `zlib1.dll`) in addition to Windows system DLLs. The builder copies required non-system runtime DLLs next to the binaries and records actual dependencies in `BUILD_INFO.json`. Do **not** assume `--enable-static` makes the whole executable self-contained.

## Pinned source inputs

Pinned to the same component versions as the Linux builder:

- FFmpeg 9.1 official release archive (`ffmpeg-9.1.tar.xz`), verified against its detached PGP signature and pinned FFmpeg release-key fingerprint.
- x264 commit `0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee` (exported to a source archive whose SHA-256 is recorded).
- x265 4.3 release archive, pinned to commit `e9b8812` and SHA-256 `83c53e4c8bbb8f1e33ed59e10a7d621d1d7801ca853910c3eb41f038b8ffb121`.

The FFmpeg build is GPL, enables `libx264`, `libx265`, `mpeg4`, and built-in AAC encoding, selects required demuxers/muxers/protocols, and never uses `--enable-nonfree`.

## Prerequisites

1. Windows 10/11 x86_64.
2. MSYS2 installed (default `C:\msys64`): https://www.msys2.org/
3. Install required MSYS2 packages in an **MSYS2 UCRT64** shell (or let the script print the command):

```bash
pacman -S --needed --noconfirm \
  mingw-w64-ucrt-x86_64-gcc \
  mingw-w64-ucrt-x86_64-cmake \
  mingw-w64-ucrt-x86_64-nasm \
  mingw-w64-ucrt-x86_64-pkgconf \
  mingw-w64-ucrt-x86_64-make \
  make git curl tar xz p7zip
```

The builder also uses PowerShell 5+/7+ and Windows Python (`python`) for small JSON/hash helpers. It does not use `sudo` and does not install MSYS2 packages automatically.

## Build

Run from PowerShell (path may contain spaces; avoid non-ASCII paths):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\builders\windows\build.ps1
```

Optional arguments:

```powershell
# Reuse downloaded/verified sources and installed x264/x265 prefix; rebuild FFmpeg/work dirs.
powershell -ExecutionPolicy Bypass -File packaging\builders\windows\build.ps1 -Clean

# Custom MSYS2 location
powershell -ExecutionPolicy Bypass -File packaging\builders\windows\build.ps1 -Msys2Root C:\msys64
```

The script:
- checks required tools;
- downloads/verifies pinned sources (FFmpeg signature + x265 SHA-256 + pinned x264 commit archive hash);
- builds static x264/x265 into `work/prefix` (reused when already present and valid);
- builds FFmpeg/FFprobe;
- copies required non-system runtime DLLs next to binaries;
- generates `LICENSES.txt` and `BUILD_INFO.json`;
- runs verification before publishing.

## Verify

```powershell
powershell -ExecutionPolicy Bypass -File packaging\builders\windows\verify.ps1
# or a specific directory:
powershell -ExecutionPolicy Bypass -File packaging\builders\windows\verify.ps1 -BinDir packaging\ffmpeg\windows-x86_64
```

The verifier checks versions, required encoders, RGBA pipe encoding (`yuv444p` for libx264/libx265, `yuv420p` for FFmpeg 9.1 mpeg4), MP4/MOV output, FFprobe frame/format inspection, AAC stream copy, app-style audio detection, executable SHA-256 values, recorded runtime dependencies, and that no unexpected FFmpeg/x264/x265 DLLs are dynamically loaded.

## Outputs

Work/sources/logs:

```text
packaging/builders/windows/work/
```

Published artifacts (PyInstaller inputs):

```text
packaging/ffmpeg/windows-x86_64/
  ffmpeg.exe
  ffprobe.exe
  *.dll                (only required non-system runtime DLLs, if any)
  LICENSES.txt
  BUILD_INFO.json
```

The final output directory is not overwritten when non-empty. Move/archive it manually after review.

## PyInstaller integration

`packaging/pyinstaller/hexglitcher.spec` expects the Windows target directory above (or `HEXGLITCHER_FFMPEG` / `HEXGLITCHER_FFPROBE` / `HEXGLITCHER_FFMPEG_LICENSES` / `HEXGLITCHER_FFMPEG_BUILD_INFO` overrides). The spec validates metadata, hashes, and that binaries run on the build host. The resolver prefers bundled `ffmpeg/` binaries inside the packaged app, so a packaged distribution must not require system FFmpeg in `PATH`.

## Cleanup

`-Clean` removes transient `work/build`, `work/logs`, and `work/stage-windows-x86_64` only. It preserves `work/sources` and `work/prefix` (including built x264/x265) for faster retries. Do not delete `work/prefix` unless you intentionally want to rebuild codecs.

## Current verification status

The builder and the PyInstaller packaging were run on Windows x86_64. The
FFmpeg/FFprobe package was built and verified, and the standalone
`dist\HexGlitcher.exe` with embedded FFmpeg/FFprobe was produced and tested.
