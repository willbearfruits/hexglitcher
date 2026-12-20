# Repository publication decisions

This release-preparation copy preserves the original Git repository metadata
(`.git`), including its commit history and remote configuration. No commits,
remotes, or history were modified during preparation.

## GitHub location

The repository remote is `https://github.com/angrlkwiiwkm/hexglitcher-evolution`
and links in [`index.html`](index.html) and the root `README.md` point to it and
to its Releases page. The GitHub Actions test workflow runs on pushes to any
branch and on pull requests, so it does not depend on the fork's default branch
name. The Windows build workflow remains tag/manual-dispatch driven; review its
release tag input when planning the first fork release.

## Flatpak application identity

The Flatpak package files currently use `io.github.willbearfruits.HexGlitcher`.
This remains unchanged because Flatpak compatibility has not been tested. If the
fork will have a separate Flatpak identity, choose its reverse-DNS app ID first,
then update these identity-coupled fields together:

- `APP` in `packaging/flatpak/build.sh` and `app-id` in the `.yml` manifest.
- The `.desktop` and `.metainfo.xml` filenames, plus their installation paths in the manifest.
- The AppStream `<id>` and `<launchable>` desktop ID.
- The desktop entry `Icon` value and the installed icon path.
- Any output bundle name or run command that should distinguish the fork.

Keep the AppStream developer name and developer ID for **willbearfruits** as original-author attribution. Keep the upstream project link as an explicitly labeled credit, or add a new fork homepage/issue tracker once its URL exists; do not direct fork bug reports to the upstream tracker. The current display name and description identify this as HexGlitcher Evolution, while the application ID stays provisional.

Do not advertise a Flatpak build as verified until the manifest has been built and installed in a suitable Flatpak environment. Its current build commands, permissions, runtime, and dependencies have not been tested as part of this preparation.

## Python distribution metadata

`pyproject.toml` keeps the upstream author attribution, `GPL-3.0-or-later`, the
existing `hexglitcher` distribution name, and import path. The release version
was reconciled to `3.1.0` in both `pyproject.toml` and
`src/hexglitcher/__init__.py`: the upstream `v3.0.0` tag already exists on the
remote at the pre-fork commit, so the Evolution fork's first tagged release is
`v3.1.0`. If publishing a Python package to an index, separately check whether
the distribution name is available and decide on versioning; do not rename the
Python import package as part of that decision.

## Release binaries

The prepared release assets live in `release-assets/` (ignored by Git) and are
intended to be uploaded to GitHub Releases separately from the source tree:
`windows-x86_64/HexGlitcher.exe`, `linux-x86_64/HexGlitcher`,
`linux-x86_64/HexGlitcher-x86_64.AppImage`, and
`macos-arm64/HexGlitcher-macOS-arm64.zip`.
