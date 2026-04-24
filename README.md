# Module spotify-viz

A Viam module that hosts LED visualizer components for a Viam-managed LED box. Each visualizer is a Camera component that drives LED animations and returns a debug image showing what it's rendering. The viz-manager orchestrator remains a Generic service.

## Models

| Model | API | Description |
|-------|-----|-------------|
| `vijayapt:spotify-viz:spotify-viz` | `rdk:component:camera` | Drives LEDs from Spotify album art. Auto-selects Comet Cycle (rich palette), Phased Cycle (3 distinct colors), or Meteor fallback. |
| `vijayapt:spotify-viz:default-viz` | `rdk:component:camera` | Always-active default LED animation (rainbow comet fallback). |
| `vijayapt:spotify-viz:weather-viz` | `rdk:component:camera` | Runs the custom WLED `Phased Cycle` effect with weather-driven colors staggered across the 3 rings. |
| `vijayapt:spotify-viz:viz-manager` | `rdk:service:generic` | Priority-based orchestrator with rotation and quiet hours. |
| `vijayapt:spotify-viz:calibration-viz` | `rdk:component:camera` | Static calibration pattern for LED strip offset alignment. |

All Camera models return a JPEG debug image via `get_images()` showing their current state, inputs, and LED command parameters.

---

## Prerequisites — Custom WLED Firmware

`spotify-viz` and `weather-viz` drive the LEDs via two **custom WLED effects** that are not in upstream WLED. You must flash your ESP32 with this fork **before** using these visualizers:

**Fork:** https://github.com/vijayvuyyuru/WLED

Effects added by the fork:

| Effect ID | Name | Used by |
|-----------|------|---------|
| 220 | Comet Cycle | spotify-viz (rich-palette branch) |
| 221 | Phased Cycle | spotify-viz (distinct-3-color branch), weather-viz |

Both effects read a per-segment `cbuf` JSON key (array of `[r,g,b]` triples) added to WLED's JSON parser.

### Quick build + flash (ESP32)

```bash
git clone https://github.com/vijayvuyyuru/WLED.git
cd WLED
npm ci && npm run build        # generate required web-UI headers
pio run -e esp32dev            # compile firmware -> build_output/release/WLED_*_ESP32.bin
```

Flash over the air via the WLED web UI (`http://<wled-host>/update` → Choose File → `WLED_*_ESP32.bin` → Update). See `AGENTS.md` in the fork for the full build reference.

If you do not flash the fork, both visualizers will send effect IDs WLED does not recognize and the LEDs will not animate as expected.

The `wled-viam` module (the `led_module` dependency referenced below) proxies JSON state to WLED verbatim — no changes needed there to pass through `cbuf`.

---

## Model vijayapt:spotify-viz:spotify-viz

Polls Spotify playback, extracts colors from album art, and drives LED animations. Automatically selects one of three animations per track based on the album's dominant-color palette:

- **Comet Cycle** (rich palette, `num_colors >= sacn_color_threshold`) — samples the album art as 3 concentric rings of 144 pie-slice sectors, linearly interpolates for smoothness, and runs the custom WLED `Comet Cycle` effect (fx 220) per segment. Each ring rotates its sampled colors on-device.
- **Phased Cycle** (sparse palette, 3 distinct dominant colors) — sends the 3 colors as a cbuf to the custom WLED `Phased Cycle` effect (fx 221) on each segment with per-segment phase offset, producing staggered color fades across the 3 rings.
- **Meteor fallback** (sparse palette, colors too similar for Phased Cycle) — one single-color WLED Meteor (fx 76) per segment, with randomized trail lengths per segment so each ring reads distinctly.

Distinctness is measured as the minimum pairwise RGB Euclidean distance between the 3 dominant colors; above `color_distinct_min` counts as distinct.

The camera output (available via `get_images()`) is a JPEG showing album art, ring/swatch visualization, effect parameters, and track info.

Both `Comet Cycle` and `Phased Cycle` are custom effects in a forked WLED build — the ESP32 firmware must be flashed with the fork at `https://github.com/vijayvuyyuru/WLED` for these effect IDs to exist.

### Configuration

```json
{
  "interval": <float>,
  "cache_path": <string>,
  "cache_paths": [<string>, ...],
  "led_module": <string>,
  "client_id": <string>,
  "client_secret": <string>,
  "redirect_uri": <string>,
  "sacn_color_threshold": <int>,
  "sacn_saturation": <float>,
  "sacn_gamma": <float>,
  "pixel_offset": <int>,
  "strip_length": <int>,
  "reverse_strip": <bool>,
  "comet_speed": <int>,
  "comet_smoothness": <int>,
  "phased_speed": <int>,
  "color_cycle_steps": <int>,
  "color_distinct_min": <float>
}
```

#### Attributes

| Name | Type | Inclusion | Description | Default |
|------|------|-----------|-------------|---------|
| `interval` | float | Required | Polling interval in seconds | |
| `cache_path` | string | Required (if `cache_paths` not set) | Path for Spotify OAuth token cache (single account) | |
| `cache_paths` | list of strings | Required (if `cache_path` not set) | Paths for multiple Spotify OAuth token caches | |
| `led_module` | string | Required | Name of the dependent LED generic component | |
| `client_id` | string | Required | Spotify OAuth client ID | |
| `client_secret` | string | Required | Spotify OAuth client secret | |
| `redirect_uri` | string | Required | Spotify OAuth redirect URI | |
| `sacn_color_threshold` | int | Optional | Minimum distinct dominant colors to use Comet Cycle; below this uses Phased Cycle / Meteor | 5 |
| `sacn_saturation` | float | Optional | Saturation boost multiplier applied to Comet Cycle ring samples | 1.5 |
| `sacn_gamma` | float | Optional | Gamma correction exponent applied to Comet Cycle ring samples | 2.2 |
| `pixel_offset` | int | Optional | Number of pixels to shift each ring before sending | 0 |
| `strip_length` | int | Optional | LEDs per ring (must match WLED segment length) | 144 |
| `reverse_strip` | bool | Optional | Reverse LED order before applying `pixel_offset` | false |
| `comet_speed` | int (0–255) | Optional | `sx` slider for Comet Cycle rotation (higher = faster) | 200 |
| `comet_smoothness` | int | Optional | Downsample→interpolate factor applied to each ring before sending (2 halves effective color resolution for smoother rotation; 1 disables) | 2 |
| `phased_speed` | int (0–255) | Optional | `sx` slider for Phased Cycle fade speed (higher = faster) | 180 |
| `color_cycle_steps` | int (2–255) | Optional | `ix` slider for Phased Cycle interpolation step count (higher = smoother fade) | 40 |
| `color_distinct_min` | float | Optional | Minimum pairwise RGB Euclidean distance required for the Phased Cycle branch; below this falls back to Meteor | 80.0 |

#### Example Configuration

**Single account, defaults:**
```json
{
  "interval": 7.0,
  "cache_path": "/path/to/.spotify_cache",
  "led_module": "wled",
  "client_id": "your_client_id",
  "client_secret": "your_client_secret",
  "redirect_uri": "https://example.com"
}
```

**Multiple accounts with tuned ring pipeline:**
```json
{
  "interval": 7.0,
  "cache_paths": ["/path/to/.cache_user1", "/path/to/.cache_user2"],
  "led_module": "wled",
  "client_id": "your_client_id",
  "client_secret": "your_client_secret",
  "redirect_uri": "https://example.com",
  "pixel_offset": 55,
  "reverse_strip": true,
  "sacn_saturation": 1.7,
  "sacn_gamma": 2.2,
  "comet_speed": 220,
  "comet_smoothness": 2,
  "phased_speed": 180,
  "color_cycle_steps": 40,
  "color_distinct_min": 80
}
```

### DoCommand

| Command | Description |
|---------|-------------|
| `{"command": "off"}` | Stops the visualization scheduler. |
| `{"command": "on"}` | Restarts the visualization scheduler. |
| `{"command": "status"}` | Returns `{"active": bool, "description": "...", "album_url": "..."}`. Works even when scheduler is stopped. |

### Ring Sampling

For the Comet Cycle branch, the album art is sampled as 3 concentric rings:

- **Ring 0 (outer)** — outer third of the image → WLED segment 0
- **Ring 1 (middle)** — middle third → WLED segment 1
- **Ring 2 (inner)** — inner third → WLED segment 2

Each ring is divided into `strip_length` angular sectors. Pixels in each sector are averaged to produce one RGB value per LED, then `sacn_saturation` / `sacn_gamma` are applied, then `reverse_strip` / `pixel_offset` are applied, then `_smooth_ring(factor=comet_smoothness)` downsamples + re-interpolates for smoother motion. The final 144-entry color buffer is sent as the segment's `cbuf`.

### Multi-Account Behavior

When configured with multiple accounts (`cache_paths`):
1. The system scans accounts in config order for one that is actively playing.
2. The first playing account becomes "sticky" — it drives the LEDs until it pauses or stops.
3. When the sticky account pauses/stops, the system rescans all accounts.
4. If no account is playing, spotify-viz does nothing and reports `{"active": false}`.

---

## Model vijayapt:spotify-viz:default-viz

An always-active default LED animation visualizer. Sends a rainbow comet pattern on "on" and turns off the LEDs on "off". The camera output shows the command parameters and on/off status.

### Configuration

```json
{
  "led_module": <string>
}
```

| Name | Type | Inclusion | Description |
|------|------|-----------|-------------|
| `led_module` | string | Required | Name of the dependent LED generic component |

### DoCommand

| Command | Description |
|---------|-------------|
| `{"command": "on"}` | Sends rainbow comet animation to the LED module |
| `{"command": "off"}` | Turns off the LED module |
| `{"command": "status"}` | Always returns `{"active": true, "description": "Default animation"}` |

---

## Model vijayapt:spotify-viz:weather-viz

A weather-based LED visualizer that polls a Viam weather sensor and drives 3 LED rings with the custom WLED `Phased Cycle` effect (fx 221). The 3 dominant weather colors are cycled per-segment with a one-color phase offset, so each ring leads the next through the fade.

The camera output shows weather data, ring colors, and effect parameters.

Requires the forked WLED firmware that provides effect ID 221.

### Configuration

```json
{
  "interval": <float>,
  "led_module": <string>,
  "weather_sensor": <string>,
  "color_cycle_steps": <int>,
  "phased_speed": <int>,
  "strip_length": <int>
}
```

| Name | Type | Inclusion | Description | Default |
|------|------|-----------|-------------|---------|
| `interval` | float | Required | Polling interval in seconds | |
| `led_module` | string | Required | Name of the dependent LED generic component | |
| `weather_sensor` | string | Required | Name of the dependent Viam sensor component | |
| `color_cycle_steps` | int (2–255) | Optional | `ix` slider for Phased Cycle interpolation step count | 40 |
| `phased_speed` | int (0–255) | Optional | `sx` slider for Phased Cycle fade speed (higher = faster) | 180 |
| `strip_length` | int | Optional | LEDs per ring (debug/render only; segment length is set on WLED) | 144 |

### Weather Sensor Contract

The sensor must return readings with at least:
- `code` (int) — WeatherAPI condition code
- `outside_f` (number) — temperature in Fahrenheit

Optional: `condition` (string), `humidity` (number).

### Weather Animations

Animations are driven by weather category and temperature:

- **Ring 0 (outer)** — weather condition color
- **Ring 1 (middle)** — temperature color
- **Ring 2 (inner)** — temperature color (deeper shade)

| | Hot (>=60F) | Cold (<60F) |
|---|---|---|
| **Sunny** | yellow / hot pink / red | yellow / purple / blue |
| **Precipitation** | cyan / hot pink / red | cyan / purple / blue |
| **Cloudy** | off / hot pink / red | off / purple / blue |
| **Thunder** | orange / purple / yellow (fixed) |
| **Unknown** | green / hot pink / red (fixed) |

### DoCommand

| Command | Description |
|---------|-------------|
| `{"command": "on"}` | Starts the weather polling scheduler |
| `{"command": "off"}` | Stops the weather polling scheduler |
| `{"command": "status"}` | Returns `{"active": true, "description": "<condition>, <temp>F"}` |

---

## Model vijayapt:spotify-viz:viz-manager

A priority-based visualizer orchestrator (Generic service). Polls visualizers for status, activates the highest-priority active program, rotates between same-tier programs, and enforces quiet hours.

### Configuration

```json
{
  "interval": <float>,
  "rotation_interval": <float>,
  "led_module": <string>,
  "quiet_hours_start": <int>,
  "quiet_hours_end": <int>,
  "programs": [
    {"name": <string>, "priority": <int>}
  ]
}
```

| Name | Type | Inclusion | Description | Default |
|------|------|-----------|-------------|---------|
| `interval` | float | Optional | Polling interval in seconds | 10.0 |
| `rotation_interval` | float | Optional | Seconds before rotating same-tier programs | 1800 |
| `led_module` | string | Required | Name of the dependent LED generic component | |
| `quiet_hours_start` | int | Optional | Hour (0-23) when quiet hours begin | 1 |
| `quiet_hours_end` | int | Optional | Hour (0-23) when quiet hours end | 9 |
| `programs` | list | Required | List of `{"name": string, "priority": int}` entries | |

Higher `priority` = checked first (e.g., spotify-viz at 10 preempts default-viz at 0).

### DoCommand

| Command | Description |
|---------|-------------|
| `{"command": "on"}` | Starts the manager's polling loop |
| `{"command": "off"}` | Stops polling and turns off the current program |
| `{"command": "status"}` | Returns active program, description, quiet hours status, tier listing, and rotation timer |

#### Status Response

```json
{
  "active_program": "spotify-viz",
  "description": "Playing: Song by Artist",
  "quiet_hours": false,
  "tiers": {"10": ["spotify-viz"], "0": ["default-viz"]},
  "rotation_elapsed_s": 120.5,
  "rotation_interval_s": 1800
}
```

### Example Configuration

```json
{
  "interval": 10.0,
  "rotation_interval": 1800,
  "led_module": "wled",
  "quiet_hours_start": 1,
  "quiet_hours_end": 9,
  "programs": [
    {"name": "spotify-viz", "priority": 10},
    {"name": "weather-viz", "priority": 5},
    {"name": "default-viz", "priority": 0}
  ]
}
```

---

## Model vijayapt:spotify-viz:calibration-viz

A static calibration pattern for determining LED strip offset and direction. Sends a distinctive color pattern via sACN so you can visually identify LED 0 and the strip direction.

**Pattern**: LED 0 = white, LEDs 1-5 = red, then four color quarters: green, blue, yellow, magenta.

The camera output shows the pattern as a ring of colored dots.

### Configuration

```json
{
  "led_module": <string>,
  "strip_length": <int>,
  "pixel_offset": <int>,
  "reverse_strip": <bool>
}
```

| Name | Type | Inclusion | Description | Default |
|------|------|-----------|-------------|---------|
| `led_module` | string | Required | Name of the dependent LED generic component | |
| `strip_length` | int | Optional | Number of LEDs per ring | 144 |
| `pixel_offset` | int | Optional | Number of pixels to shift the pattern | 0 |
| `reverse_strip` | bool | Optional | Reverse the pattern order | false |

### DoCommand

Offset and reverse can be adjusted at runtime without reconfiguring:

| Command | Description |
|---------|-------------|
| `{"command": "on"}` | Sends the calibration pattern to all 3 rings |
| `{"command": "on", "offset": 55}` | Sends the pattern shifted by 55 pixels |
| `{"command": "on", "offset": 55, "reverse": true}` | Shifted and reversed |
| `{"command": "off"}` | Turns off the LEDs |
| `{"command": "status"}` | Returns current offset value |

### Calibration Workflow

1. Configure calibration-viz with your `led_module`
2. Send `{"command": "on"}` — find the white dot on the physical strip
3. Adjust offset: `{"command": "on", "offset": 10}`, `{"command": "on", "offset": 20}`, etc.
4. Try `{"command": "on", "reverse": true}` if colors run the wrong direction
5. Once aligned, use the same `pixel_offset` and `reverse_strip` values in your spotify-viz config
