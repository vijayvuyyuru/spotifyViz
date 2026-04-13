# Module spotify-viz

A Viam module that hosts LED visualizer components for a Viam-managed LED box. Each visualizer is a Camera component that drives LED animations and returns a debug image showing what it's rendering. The viz-manager orchestrator remains a Generic service.

## Models

| Model | API | Description |
|-------|-----|-------------|
| `vijayapt:spotify-viz:spotify-viz` | `rdk:component:camera` | Drives LEDs from Spotify album art colors. Supports effect mode and per-pixel sACN mode. |
| `vijayapt:spotify-viz:default-viz` | `rdk:component:camera` | Always-active default LED animation (rainbow comet fallback). |
| `vijayapt:spotify-viz:weather-viz` | `rdk:component:camera` | Weather-based LED animations from a Viam sensor. |
| `vijayapt:spotify-viz:viz-manager` | `rdk:service:generic` | Priority-based orchestrator with rotation and quiet hours. |
| `vijayapt:spotify-viz:calibration-viz` | `rdk:component:camera` | Static calibration pattern for LED strip offset alignment. |

All Camera models return a JPEG debug image via `get_images()` showing their current state, inputs, and LED command parameters.

---

## Model vijayapt:spotify-viz:spotify-viz

Polls Spotify playback, extracts colors from album art, and drives LED animations. Supports two modes:

- **Effect mode** (default) — extracts 3 dominant colors and sends WLED Breathe/Meteor effects via HTTP
- **sACN mode** — samples the album art as 3 concentric rings of 144 pie-slice sectors and sends per-pixel RGB data via E1.31 sACN, with optional rotation animation

The camera output shows album art, color swatches/ring visualization, segment parameters, and track info.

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
  "sacn_mode": <bool>,
  "sacn_fps": <float>,
  "sacn_saturation": <float>,
  "sacn_gamma": <float>,
  "pixel_offset": <int>,
  "strip_length": <int>,
  "reverse_strip": <bool>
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
| `sacn_mode` | bool | Optional | Enable per-pixel sACN mode instead of effect mode | false |
| `sacn_fps` | float | Optional | Frames per second for rotation animation (0 = static) | 0 |
| `sacn_saturation` | float | Optional | Saturation boost multiplier for sACN pixels | 1.5 |
| `sacn_gamma` | float | Optional | Gamma correction exponent for sACN pixels | 2.2 |
| `pixel_offset` | int | Optional | Number of pixels to shift the LED array | 0 |
| `strip_length` | int | Optional | Number of LEDs per ring | 144 |
| `reverse_strip` | bool | Optional | Reverse the LED order before applying offset | false |

#### Example Configuration

**Effect mode (single account):**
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

**sACN mode with rotation (multiple accounts):**
```json
{
  "interval": 7.0,
  "cache_paths": ["/path/to/.cache_user1", "/path/to/.cache_user2"],
  "led_module": "wled",
  "client_id": "your_client_id",
  "client_secret": "your_client_secret",
  "redirect_uri": "https://example.com",
  "sacn_mode": true,
  "sacn_fps": 30,
  "pixel_offset": 55,
  "reverse_strip": true,
  "sacn_saturation": 1.5,
  "sacn_gamma": 2.2
}
```

### DoCommand

| Command | Description |
|---------|-------------|
| `{"command": "off"}` | Stops the visualization scheduler and rotation animator. |
| `{"command": "on"}` | Restarts the visualization scheduler. |
| `{"command": "status"}` | Returns `{"active": bool, "description": "...", "album_url": "..."}`. Works even when scheduler is stopped. |

### sACN Mode

In sACN mode, the album art is sampled as 3 concentric rings:

- **Ring 0 (outer)** — outer third of the image → sACN universe 1
- **Ring 1 (middle)** — middle third → sACN universe 2
- **Ring 2 (inner)** — inner third → sACN universe 3

Each ring is divided into `strip_length` angular sectors. Pixels in each sector are averaged to produce one RGB value per LED. Colors are enhanced with configurable saturation boost and gamma correction.

When `sacn_fps > 0`, a background thread rotates all rings by 1 LED per frame, creating a spinning animation. The thread is torn down on album change (then restarted with new colors) and on module close.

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

A weather-based LED visualizer that polls a Viam weather sensor and drives 3 LED rings with weather-appropriate Breathe animations. The camera output shows weather data, ring colors, and segment parameters.

### Configuration

```json
{
  "interval": <float>,
  "led_module": <string>,
  "weather_sensor": <string>
}
```

| Name | Type | Inclusion | Description |
|------|------|-----------|-------------|
| `interval` | float | Required | Polling interval in seconds |
| `led_module` | string | Required | Name of the dependent LED generic component |
| `weather_sensor` | string | Required | Name of the dependent Viam sensor component |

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
