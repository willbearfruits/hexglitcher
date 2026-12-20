# Changelog

## 3.1.0 — HexGlitcher Evolution

First tagged release of the HexGlitcher Evolution fork, based on upstream
HexGlitcher 3.0.0 (the upstream `v3.0.0` tag is kept for its original release).
This release adds the Evolution features below and standalone builds for
Windows x86_64, Linux x86_64, and macOS arm64 with bundled FFmpeg/FFprobe.

### Evolution fork additions

- Added a shared deterministic, indexed frame-sequence API used by animation preview and export.
- Added Static, Random, and Evolution animation modes, with frame results reproducible by configuration and index.
- Added a worker-based Animation Preview with frame navigation, playback controls, progress, cancellation, and a disk-backed sequence cache with a bounded in-memory LRU.
- Added an Evolution Engine and editor for independent trajectories attached to individual effect-instance parameters. Rules support Ping Pong, Loop, and Random Smooth behaviors, Linear/Sine/Smooth curves, phase, speed, and enable controls.
- Added animation export to GIF, numbered PNG sequences, and MP4 through **Export Animation**. Export uses the shared frame generator; available settings include GIF loop/dithering/parameter sweep, optional PNG metadata, and MP4 codec/quality controls.
- Added Evolution compatibility metadata for selected numeric parameters while preserving static behavior for unsupported settings and older `.glitch` projects.
- Added per-instance operation identifiers and Evolution rules to `.glitch` persistence.
- Expanded deterministic preview/export tests, Evolution validation, and Windows packaging/test workflows.
- Added standalone packaging for Windows x86_64, Linux x86_64 (ELF and AppImage), and macOS arm64 (`.app` ZIP) with embedded FFmpeg/FFprobe.
