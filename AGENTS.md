# Agent guidance

Read [CLAUDE.md](CLAUDE.md) for the concise architecture, workflow, and test guidance.

- Application code is under `src/hexglitcher/`; tests are under `tests/`.
- Keep the engine Qt-free and preserve existing still-image/effect behavior when changing animation code.
- Animation Preview and GIF, PNG Sequence, and MP4 export share indexed `FrameSequence` generation. Evolution rules attach to individual operation instances and explicitly supported numeric parameters.
- Run the complete suite with `python -m pytest -q`. For headless Qt tests, set `QT_QPA_PLATFORM=offscreen`.
- The package declares Python `>=3.10`; dependencies and optional extras are in `pyproject.toml`.
- Do not assume a repository namespace, Flatpak application ID, release URL, branch name, or remote until the maintainers choose one.
