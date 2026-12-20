# Native Linux FFmpeg build

This builder produces a native Linux x86_64 `ffmpeg`/`ffprobe` pair for
HexGlitcher Evolution. It was built and verified on EndeavourOS with glibc
2.44; Arch Linux uses the same package set and toolchain. Compatibility with
other Linux distributions is not guaranteed.

Pinned source inputs:

- FFmpeg 9.1 official release archive, verified against its detached PGP
  signature and the pinned FFmpeg release-key fingerprint in `build.sh`. The
  public key is obtained from FFmpeg's official `ffmpeg-devel.asc` URL and its
  full fingerprint is checked before signature verification.
- x264 commit `0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee`; the builder exports
  that exact commit to a source archive and records its SHA-256.
- x265 4.3 release archive, pinned to commit `e9b8812` and SHA-256
  `83c53e4c8bbb8f1e33ed59e10a7d621d1d7801ca853910c3eb41f038b8ffb121`.

The FFmpeg build is GPL, enables `libx264`, `libx265`, `mpeg4`, and built-in
AAC encoding (AAC is used by existing audio-export test fixtures), retains
default demuxers/decoders, and selects MOV/MP4 plus null muxers and file/pipe
protocols. `--enable-nonfree` is never used. x264/x265 and FFmpeg's own
libraries are built as static archives and embedded in the command-line tools.
The executables dynamically link required OS runtime libraries.

`--pkg-config-flags=--static` remains enabled so pkg-config returns the static
x264/x265 archives and their private link requirements. It does not force
system libraries to link statically. The unconditional `-static` linker option
has been removed; this avoids requiring unavailable static system runtime
archives such as `libgcc_s.a` on some Arch toolchains.

`BUILD_INFO.json` records the FFmpeg, x264 and x265 configuration arguments in
a structured `configuration` object (the same layout as the Windows builder),
the parsed `runtime_dependencies` and raw `ldd_output` for both executables,
and the highest required GLIBC symbol version (`required_glibc_versions`)
reported by `objdump -T`.

## EndeavourOS packages

Install these packages manually before running the build:

```bash
sudo pacman -S --needed base-devel coreutils cmake nasm pkgconf git curl gnupg xz python
```

The script checks its commands before building and prints this package command
if anything is missing. It never invokes `sudo` or installs dependencies.

## Transfer from Windows

Copy the whole `hexglitcher-evolution` project directory to the Linux machine,
including `packaging/builders/linux/`. Do not copy Windows virtual environments
or caches; they are not needed. Open a terminal in the transferred project.

## Build and verification

The scripts discover the project root relative to their own location. Run them
with an absolute path from any working directory, or from the project root as
shown here:

```bash
bash packaging/builders/linux/build.sh
```

The project, builder work/output paths, and an explicitly configured `TMPDIR`
must contain ASCII characters. The builder checks this before starting and
prints an actionable error if a path contains non-ASCII characters. Spaces in
paths are supported.

To rebuild from clean transient build directories while reusing verified
source inputs and installed x264/x265 libraries:

```bash
bash packaging/builders/linux/build.sh --clean
```

The build script runs the verification suite before staging artifacts. To run
verification again later:

```bash
bash packaging/builders/linux/verify.sh
```

The verifier creates temporary test assets and removes its own temporary
directory on exit. It tests RGBA pipe input, all three requested video encoders,
yuv444p output for libx264/libx265 and yuv420p for FFmpeg's built-in mpeg4
encoder, MP4/MOV muxing, AAC stream copy, the FFprobe queries used by the
application, metadata, runtime linkage and executable hashes. FFmpeg 9.1's
[mpeg4 encoder advertises only yuv420p](https://github.com/FFmpeg/FFmpeg/blob/n9.1/libavcodec/mpeg4videoenc.c#L1251-L1261),
so the verifier checks its supported output format instead of requiring yuv444p.
It prints and records every `ldd` dependency, rejects unresolved or non-system dependencies,
and confirms x264/x265 and FFmpeg libraries are not loaded as shared objects.
A failed test returns a nonzero exit status; x264/x265 yuv444p checks remain
strict.

After the build succeeds, run the application's MP4 export tests with the
bundled pair selected through the existing resolver overrides:

```bash
HEXGLITCHER_FFMPEG="$PWD/packaging/ffmpeg/linux-x86_64/ffmpeg" \
HEXGLITCHER_FFPROBE="$PWD/packaging/ffmpeg/linux-x86_64/ffprobe" \
PATH="$PWD/packaging/ffmpeg/linux-x86_64:$PATH" \
PYTHONPATH=src QT_QPA_PLATFORM=offscreen \
python3 -m pytest tests/test_animation_exports.py -q
```

## Outputs and logs

Build work, pinned source archives, the pinned x264 checkout, and logs remain
under:

```text
packaging/builders/linux/work/
```

Successful output is staged at:

```text
packaging/ffmpeg/linux-x86_64/
```

It contains `ffmpeg`, `ffprobe`, `LICENSES.txt`, and `BUILD_INFO.json`. These
four files are the inputs expected by the existing PyInstaller packaging.
Retain the `work/sources` source materials, this build/verification script,
configuration recorded in `BUILD_INFO.json`, and logs for reproducibility and
GPL corresponding-source distribution. The project has not undergone a legal
compliance review, and codec patent obligations remain unresolved.

## Linux runtime compatibility

The verified build host is **EndeavourOS with glibc 2.44**. These are
dynamically linked Linux executables, not distribution-independent static
binaries. They require a compatible glibc and the system libraries listed in
`BUILD_INFO.json`/`ldd` output. Compatibility with other distributions or older
glibc versions has not been tested and is not guaranteed; test the binaries on
the oldest supported Linux distribution before relying on them. Do not assume
one EndeavourOS build runs on every Linux distribution.

`packaging/pyinstaller/hexglitcher.spec` accepts `dynamic` linkage only for
`linux-x86_64`, and only when metadata lists dependencies for both executables.
It also runs the binaries on the build host. PyInstaller bundles FFmpeg and
FFprobe, not glibc or these host libraries, so the resulting application still
requires compatible Linux system libraries. Windows/macOS linkage policy is
unchanged.

To collect logs and metadata for review on Windows:

```bash
tar -czf hexglitcher-linux-ffmpeg-results.tar.gz \
  packaging/builders/linux/work/sources \
  packaging/builders/linux/work/logs \
  packaging/ffmpeg/linux-x86_64 \
  packaging/builders/linux/build.sh \
  packaging/builders/linux/verify.sh \
  packaging/builders/linux/README.md
```

Copy that archive back to the Windows project or attach it for review. Keep
source archives available with the corresponding binaries when distributing.

## Cleanup

To remove build products while preserving downloaded/verified source materials:

```bash
rm -rf -- packaging/builders/linux/work/build \
  packaging/builders/linux/work/logs \
  packaging/builders/linux/work/stage-linux-x86_64
```

The builder's `--clean` option performs that cleanup safely before a new build.
It preserves the source and prefix directories, including installed codec
libraries. Do not remove `work/prefix` if you want to reuse already built x264
and x265. The final output directory is never overwritten; move or archive an
existing output manually after reviewing it before another build.

## Retrying FFmpeg configuration

The earlier builder exported the prefix search path but neither pinned nor
passed the `PKG_CONFIG` executable. An inherited `PKG_CONFIG` override could
therefore make FFmpeg use a different tool than the manually tested
`pkg-config` command. It also set `PKG_CONFIG_LIBDIR` to only the prefix, which
replaced normal system metadata directories. The exported `PKG_CONFIG_PATH`
itself should flow through the configure subshell, so without the failed
machine's environment/log, it is not possible to determine which condition
triggered that specific run.

The builder selects the `pkg-config` executable by its resolved path, exports
the pinned prefix through `PKG_CONFIG_PATH`, clears inherited
`PKG_CONFIG_LIBDIR`/`PKG_CONFIG_SYSROOT_DIR` overrides, and passes the executable
explicitly to FFmpeg `configure`. Clearing `PKG_CONFIG_LIBDIR` is intentional:
it replaces pkg-config's standard system search directories, while the prefix
directory in `PKG_CONFIG_PATH` is searched first without hiding system metadata.
Before configure, the script runs static-resolution probes for x264 and x265 and
logs their versions and flags. If these probes fail, FFmpeg configuration does
not start and the prefix is left in place for inspection.

## Current verification status

The build was completed and verified on **EndeavourOS with glibc 2.44**:
compilation, functional FFmpeg checks (libx264/libx265/mpeg4/aac encoders, RGBA
input, yuv444p for libx264/libx265, yuv420p for FFmpeg 9.1's built-in mpeg4
encoder, MP4/MOV output for all three video encoders, FFprobe frame/format
inspection, AAC audio stream copy, and application-style FFprobe audio
detection) and the `verify.sh` metadata comparison all passed.

The standalone Linux x86_64 ELF and AppImage were built from the resulting
package with the PyInstaller spec and include the embedded FFmpeg/FFprobe.
Compatibility with other distributions or older glibc versions has not been
tested.

### Root cause of the earlier metadata failure (resolved)

Two independent defects in the verifier, not in the FFmpeg build:

1. **Wrong linkage key.** `build.sh` records FFmpeg's linkage as `"linkage"`
   and FFprobe's as `"ffprobe_linkage"` (the same layout as the Windows
   builder). `verify.sh` checked `info.get(f"{key}_linkage")` for both tools,
   so for `ffmpeg` it looked for a non-existent `"ffmpeg_linkage"` key and
   always compared `None != "dynamic"`. This is the failure that was reported.
2. **Unterminated Python heredoc.** After the dependency loop, the first
   `python3 - ... <<'PY'` block was not closed with a `PY` line. The following
   `python3` invocation and SHA-256 block were swallowed as Python source. It
   never surfaced earlier only because the wrong-linkage check aborted first;
   once that was fixed, the block failed with
   `NameError: name 'python3' is not defined`.

The path/loader normalization changes described in earlier revisions were
kept, but they were not the cause of the reported failure.

### Fixes applied

- `verify.sh` checks `linkage` for FFmpeg and `ffprobe_linkage` for FFprobe,
  and keeps the metadata, dependency and SHA-256 checks in one properly
  terminated Python heredoc.
- Runtime dependency inventories are compared as sorted `(name, kind)` pairs
  rather than by absolute resolved path or list order. This remains meaningful
  across glibc updates (`libm.so.6` -> `libm-2.4x.so`) while every actual and
  recorded path is still required to be under standard system library roots.
- Both loader forms are normalized (`ld-linux... => /path (addr)` and
  `/path (addr)`), and forbidden FFmpeg/x264/x265 libraries are rejected by
  both soname and path basename.
- `verify.sh` also validates the metadata required by the PyInstaller spec:
  target, FFmpeg version output, nonfree exclusion, enabled encoders, source
  archive hashes, executable hashes, structured or legacy string
  `configuration`, linkage keys and `LICENSES.txt` markers.
  `required_glibc_versions` is validated when present (optional for metadata
  from earlier builds).
- `build.sh` writes `configuration` as the same structured object as the
  Windows builder (`ffmpeg_configure_args`, `x264_configure_args`,
  `x265_cmake_args`) instead of a JSON-encoded string, and records
  `required_glibc_versions` for both executables from `objdump -T`.
  `objdump` (binutils, part of `base-devel`) is now a checked required tool.
- `build.sh` also rejects forbidden libraries by path basename.

These changes were checked on Windows with `bash -n`, an AST parse of the
`build.sh` Python block, regex tests for the GLIBC parser, and a mock-`ldd`
harness executing the real `verify.sh` Python block for matching,
legacy-metadata, glibc-update, loader-variant and negative cases. That is not a
substitute for a native run.

### Re-verification on EndeavourOS

To re-run verification on an existing build machine, without recompiling:

```bash
bash packaging/builders/linux/verify.sh packaging/builders/linux/work/stage-linux-x86_64
```

If the stage was not preserved, verify the published directory instead:

```bash
bash packaging/builders/linux/verify.sh packaging/ffmpeg/linux-x86_64
```

Do **not** rerun `build.sh` just to re-verify: it removes and rebuilds
`work/build` and `work/stage-linux-x86_64`. If verification still fails, keep
the full output and `ldd -v` for `ffmpeg` and `ffprobe`, plus the existing
`BUILD_INFO.json`, for diagnosis.

Unlike the Windows builder, `build.sh` has no `--post-build-only` mode yet.
Re-verification uses `verify.sh`; regenerating `BUILD_INFO.json` (for example
to add `required_glibc_versions`) currently requires a full rebuild or a future
post-build mode. The existing stage's string `configuration`, un-normalized
paths and missing `required_glibc_versions` are all accepted by `verify.sh` and
by `packaging/pyinstaller/hexglitcher.spec`.

After verification passes on the stage, publishing the existing four files is
a separate manual step (`build.sh` refuses to overwrite a non-empty output
directory and would rebuild the stage):

```bash
mkdir -p packaging/ffmpeg/linux-x86_64
install -m 755 packaging/builders/linux/work/stage-linux-x86_64/ffmpeg \
  packaging/builders/linux/work/stage-linux-x86_64/ffprobe \
  packaging/ffmpeg/linux-x86_64/
install -m 644 packaging/builders/linux/work/stage-linux-x86_64/LICENSES.txt \
  packaging/builders/linux/work/stage-linux-x86_64/BUILD_INFO.json \
  packaging/ffmpeg/linux-x86_64/
bash packaging/builders/linux/verify.sh packaging/ffmpeg/linux-x86_64
```

Do not overwrite an existing release directory. For the standalone PyInstaller
Linux build, build with
`pyinstaller --noconfirm packaging/pyinstaller/hexglitcher.spec` and then check
that the frozen app resolves `_MEIPASS/ffmpeg/ffmpeg` and
`_MEIPASS/ffmpeg/ffprobe` with no system FFmpeg in `PATH`. The frozen entry
point's `--self-test` mode (`packaging/pyinstaller/entry.py`) is platform-aware:
it checks bundled MinGW/UCRT runtime DLLs only on Windows and on Linux/macOS
expects the host system runtime libraries instead.
