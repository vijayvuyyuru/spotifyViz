# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A Viam module (`vijayapt:spotify-viz`) that hosts multiple LED visualizer services. Each model is a `Generic` + `EasyResource` subclass auto-discovered by `Module.run_from_registry()`.

**Models provided:**
- `vijayapt:spotify-viz:spotify-viz` — drives LEDs from Spotify album art colors
- `vijayapt:spotify-viz:weather-viz` — (stubbed) weather-based LED visualizer

## Build & Run Commands

```bash
# First-time setup (creates venv, installs requirements.txt)
./setup.sh

# Run locally as a Viam module
./run.sh

# Build a PyInstaller binary + archive for deployment
./build.sh          # produces dist/main and dist/archive.tar.gz
```

Deployment is automated via GitHub Actions on semver tags (`.github/workflows/deploy.yml` using `viamrobotics/build-action`).

## Architecture

**Entry point**: `src/main.py` — imports all model classes and registers the module with `Module.run_from_registry()`. Adding a new model requires: create the class, import it in `main.py`, add it to `meta.json`.

**Models** (each in `src/models/`):

### spotify-viz (`src/models/spotify_viz.py`)
`SpotifyViz` class implements `Generic` + `EasyResource`.

Key lifecycle:
- `validate_config` — enforces required attributes: `interval`, `cache_path` or `cache_paths`, `led_module`, `client_id`, `client_secret`, `redirect_uri`. Returns `led_module` as an implicit dependency.
- `reconfigure` — authenticates with Spotify via `spotipy.SpotifyOAuth` (one client per cache path), resolves the LED component dependency, starts an `APScheduler` async interval job that calls `visualize()`.
- `visualize()` — polls Spotify playback with **multi-account stickiness**: the first playing account "sticks" until it pauses/stops, then the system scans other accounts. Downloads album art, extracts 3 dominant colors (blur → k-means palette → HSV-distance filtering → saturation/gamma enhancement), generates LED animation commands (`pulse`/`comet`), and sends them to the LED module via `do_command`. Turns LEDs off between 1am–9am.
- `do_command` — accepts `{"command": "off"}` and `{"command": "on"}` for manual control.
- `close` — stops the scheduler and event loop.

**LED command protocol**: Commands are dicts keyed by ring index (`"0"`, `"1"`, `"2"`), each containing animation type, color, speed, and optional parameters (tail_length, period). The LED module (external dependency) interprets these.

### weather-viz (`src/models/weather_viz.py`)
`WeatherViz` — stubbed `Generic` + `EasyResource`. Lifecycle methods are present but contain no real logic yet. `do_command` returns `{"error": "Not implemented"}`.

**test.py** (gitignored) — standalone script for local experimentation. Connects directly to a Viam machine, extracts concentric ring data from album art (3 rings × 144 sectors), generates per-pixel LED commands with configurable offsets, and saves visualizations to `ring_visualizations/`.

## Configuration

The module requires these attributes in the Viam machine config:
- `interval` (float) — polling interval in seconds
- `cache_path` (string) — path for Spotify OAuth token cache (single account)
- `cache_paths` (list of strings) — paths for multiple Spotify OAuth token caches (multi-account; takes precedence over `cache_path` if both are set)
- `led_module` (string) — name of the dependent LED generic component
- `client_id`, `client_secret`, `redirect_uri` — Spotify OAuth credentials

## Key Dependencies

- `viam-sdk` — Viam module framework
- `spotipy` — Spotify Web API client
- `Pillow` — image processing (blur, palette extraction)
- `APScheduler` — async interval scheduling for the visualization loop
