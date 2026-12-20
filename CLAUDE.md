# Project guide

HexGlitcher Evolution is an experimental fork of the PySide6 HexGlitcher image databender. It retains the layered effect editor and adds deterministic animation preview and parameter Evolution. Python support is declared as `>=3.10`; runtime and development dependencies are declared in `pyproject.toml`.

## Repository layout

- `src/hexglitcher/engine/`: documents, layers, effects, frame sequences, and Evolution rules.
- `src/hexglitcher/ops/`: registered byte-domain and pixel-domain effects plus parameter metadata.
- `src/hexglitcher/formats/`: format detection and format-specific helpers.
- `src/hexglitcher/io/`: `.glitch` persistence and still/animation exporters.
- `src/hexglitcher/render/`: background render, preview, sequence, and export workers.
- `src/hexglitcher/ui/`: main window, integrated Animation Preview, Evolution Editor, and dialogs.
- `src/hexglitcher/presets/`: Looks and Surprise presets.
- `tests/`: engine, animation, export, and Qt UI tests.
- `docs/`: user and implementation notes; `packaging/` contains Windows and Flatpak build inputs.

## Architecture and behavior

The engine is Qt-free. A `Document` contains compositing layers and non-destructive operation stacks. Byte-domain effects run before decoding; pixel-domain effects run after decoding. Operations are registered in `ops/` and their `ParamSpec` metadata drives the UI. Keep existing effect behavior unchanged unless a task explicitly requires otherwise.

`FrameSequenceConfig` is immutable. `FrameSequence` can render any frame by index or iterate frames, with Static, Random, and Evolution modes. Frame generation is deterministic for the same document, seed, settings, and index; request order does not determine the result. Animation Preview renders in a worker and writes frames to a temporary disk cache with a bounded 64 MiB in-memory LRU. Playback and scrubbing read the cache.

The Evolution Editor stores immutable rules per operation-instance UID and parameter. Only parameters explicitly declared animatable are editable. Supported behavior types are Ping Pong, Loop, and Random Smooth; curves are Linear, Sine, and Smooth. Compatibility remains effect-specific; see [`docs/evolution_engine.md`](docs/evolution_engine.md).

Use the main toolbar's **Export Animation** entry point for GIF, PNG Sequence, and MP4. Export uses the shared frame sequence; MP4 requires FFmpeg and FFprobe. GIF has format-specific loop, dithering, and parameter-sweep controls. `.glitch` files preserve editable projects and Evolution rules; image sources are embedded, while video sources are path references.

## Development and verification

Create an environment and install development dependencies with:

```shell
python -m venv .venv
python -m pip install -e ".[dev]"
```

Run the full test suite from the repository root:

```shell
python -m pytest -q
```

For headless Qt tests, set `QT_QPA_PLATFORM=offscreen` in the environment. Tests that require FFmpeg/FFprobe skip when those executables are unavailable. The application can be launched with `hexglitcher` after installation or `python -m hexglitcher` when `src` is on `PYTHONPATH`.

Do not assume a GitHub repository URL, Git remote, default branch, release destination, or Flatpak application ID until maintainers choose them. Preserve the upstream author attribution and license notices.
