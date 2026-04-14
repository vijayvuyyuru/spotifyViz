# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A Viam module (`vijayapt:spotify-viz`) that hosts multiple LED visualizer components and an orchestrator service. Visualizers are Camera components that drive LEDs and return debug images. The viz-manager remains a Generic service.

**Models provided:**
- `vijayapt:spotify-viz:spotify-viz` — Camera. Drives LEDs from Spotify album art colors. Supports effect mode (WLED animations) and sACN mode (per-pixel circular sampling).
- `vijayapt:spotify-viz:weather-viz` — Camera. Weather-based LED animations from a Viam sensor.
- `vijayapt:spotify-viz:default-viz` — Camera. Default LED animation (rainbow comet), always reports active.
- `vijayapt:spotify-viz:viz-manager` — Generic service. Priority-based orchestrator that polls visualizers and manages rotation/quiet hours.
- `vijayapt:spotify-viz:calibration-viz` — Camera. Static calibration pattern for LED strip offset alignment.

## Build & Run Commands

```bash
# First-time setup (creates .venv, installs requirements.txt)
./setup.sh

# Run locally as a Viam module
./run.sh

# Build a PyInstaller binary + archive for deployment
./build.sh          # produces dist/main and dist/archive.tar.gz
```

Deployment is automated via GitHub Actions on semver tags. Supports `linux/amd64`, `linux/arm64`, `darwin/arm64`.

## Architecture

**Entry point**: `src/main.py` — imports all model classes. Adding a new model requires: create the class, import it in `main.py`, add it to `meta.json`.

**All Camera models** return a JPEG debug image via `get_images()` showing inputs, output animation parameters, and current state. Images are generated alongside each LED command.

**Models** (each in `src/models/`):

### spotify-viz (`src/models/spotify_viz.py`)
`SpotifyViz` class implements `Camera` + `EasyResource`.

**Two visualization modes**, selected dynamically per album based on color count:
- **Effect mode** (< `sacn_color_threshold` colors): Extracts 3 dominant colors, sends WLED Fade/Meteor effects via HTTP (Shape B passthrough).
- **sACN mode** (>= `sacn_color_threshold` colors): Samples album art as 3 concentric rings of pie-slice sectors, applies saturation boost + gamma correction, sends per-pixel RGB data via sACN frame commands (Shape C).

Key lifecycle:
- `validate_config` — enforces required attributes: `interval`, `cache_path` or `cache_paths`, `led_module`, `client_id`, `client_secret`, `redirect_uri`.
- `new()` — authenticates with Spotify (one client per cache path), resolves LED module dependency, starts APScheduler.
- `visualize()` — polls Spotify → downloads album art → extracts colors → branches on color count:
  - Effect mode: blur → k-means → enhance → generate WLED segments → do_command
  - sACN mode: circular sampling → enhance → build frame → do_command (or start/update RotationAnimator)
- `do_command` — accepts `off`/`on`/`status`. Status returns track info + album_url.
- `close` — stops scheduler, animator.

**RotationAnimator**: Background thread that rotates sACN ring data by 1 LED per tick. Sends frames via `asyncio.run_coroutine_threadsafe` on the main event loop. Created on first sACN album, updated via `update_rings()` on album change, stopped on no playback/off/close.

**Debug camera output (effect mode)**: Album art, 3 overlapping color swatches, segment parameters, color list.
**Debug camera output (sACN mode)**: Album art, 3 concentric rings of colored dots, config params, sample pixels.

Config attributes:
- `interval` (float, required) — polling interval in seconds
- `cache_path`/`cache_paths` — Spotify OAuth token cache paths
- `led_module` (string, required) — dependent LED component name
- `client_id`, `client_secret`, `redirect_uri` — Spotify OAuth credentials
- `sacn_color_threshold` (int, optional, default 5) — colors >= this use sACN mode
- `sacn_fps` (float, optional, default 30) — rotation animation FPS (0 = static)
- `sacn_saturation` (float, optional, default 1.5) — saturation boost for sACN pixels
- `sacn_gamma` (float, optional, default 2.2) — gamma correction for sACN pixels
- `pixel_offset` (int, optional, default 0) — LED array shift in pixels
- `strip_length` (int, optional, default 144) — LEDs per ring
- `reverse_strip` (bool, optional, default false) — reverse LED order

### weather-viz (`src/models/weather_viz.py`)
`WeatherViz` implements `Camera` + `EasyResource`. Polls a Viam weather sensor, classifies weather condition x temperature into a 3-ring Breathe animation. Debug image shows weather data, ring colors, segment params.

### default-viz (`src/models/default_viz.py`)
`DefaultViz` implements `Camera` + `EasyResource`. Sends `rainbow_comet_command` on `"on"`, `off_command` on `"off"`, always reports `{"active": true}`. Debug image shows command parameters.

### calibration-viz (`src/models/calibration_viz.py`)
`CalibrationViz` implements `Camera` + `EasyResource`. Sends a static sACN calibration pattern: LED 0 = white, 1-5 = red, then green/blue/yellow/magenta quarters. Accepts runtime offset/reverse via DoCommand for iterative calibration. Debug image shows the ring pattern.

### viz-manager (`src/models/viz_manager.py`)
`VizManager` implements `Generic` + `EasyResource`. Priority-based orchestrator. Polls visualizers, activates highest-priority active program, rotates same-tier programs. Enhanced status returns tiers, rotation timer.

### Shared constants (`src/models/led_commands.py`)
WLED effect IDs (`FX_SOLID=0`, `FX_BREATHE=2`, `FX_FADE=12`, `FX_RAINBOW=9`, `FX_METEOR=76`), palette IDs (`PAL_RAINBOW=11`), shared commands (`off_command`, `rainbow_comet_command`), `find_dependency()` helper.

### LED Command Protocol
Commands are WLED-native JSON payloads:
- **Effect commands** (Shape B): `{"on": true, "seg": [{"id": 0, "fx": 12, "col": [[r,g,b]], "pal": 0, "sx": 128, "ix": 255}, ...]}` — passed through to WLED's `/json/state` with `lor: 0` injected by the WLED module.
- **Frame commands** (Shape C): `{"command": "frame", "rings": {"0": [R,G,B,...], "1": [...], "2": [...]}}` — 144 pixels x 3 channels per ring, sent via sACN. WLED module sets `lor: 1`.

The WLED module manages all sACN ↔ HTTP switching transparently.

### Visualizer Protocol
Every visualizer must support `do_command` with `{"command": "on"}`, `{"command": "off"}`, and `{"command": "status"}`. Status must be callable even when the visualizer is off.

### Utility Scripts
- `generate_cache.py` — standalone script to generate a spotipy `.cache` file via OAuth flow

## Key Dependencies

- `viam-sdk` (0.73.1) — Viam module framework
- `spotipy` — Spotify Web API client
- `Pillow` — image processing (blur, palette extraction, debug image rendering)
- `APScheduler` — async interval scheduling for visualization loops
