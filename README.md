# XPORT — Blender ↔ Houdini bridge

Addon and Houdini exporter node for a two-way asset pipeline: B→H export of
rigs, meshes and materials, and H2B import of USD stages and animated glTF
characters.

*Документация на русском: [README.ru.md](README.ru.md)*

## Requirements

- Blender 5.2+ (tested on 5.3)
- Houdini 20.5+ (tested on 21.0)

## Install

1. Copy `h2b_exporter.hdalc` from the release archive to
   `~/Documents/houdiniXX.X/otls/`.
2. Install the addon zip: Blender → Preferences → Add-ons → Install from Disk.
3. Open the panel: 3D Viewport → Sidebar (`N`) → **XPORT**.

## Repository layout

| Path | Contents |
|---|---|
| `work/houdini_bridge/` | addon source (canon) |
| `work/docs/` | user manual |
| `work/tests/` | headless smoke tests |

## Status

v0.9.8 — animated glTF characters (armature + skin + action), H2B USD with
incremental `geo.usdc`, node-side `build` / `playback` job actions. Release
archives live in GitHub Releases.

## License

GNU GPL v3.0 or later — see `LICENSE` and `NOTICE.md`.
