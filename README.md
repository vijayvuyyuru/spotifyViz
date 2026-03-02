# Module spotify-viz

This module hosts LED visualizer services for a Viam-managed LED box. Each model drives animations from a different data source.

Currently provided models:
- **spotify-viz** — drives LEDs from Spotify album art colors (supports multi-account stickiness)
- **default-viz** — always-active default LED animation (rainbow comet fallback)
- **viz-manager** — priority-based orchestrator that polls visualizers, rotates same-tier programs, and enforces quiet hours
- **weather-viz** — drives LEDs with weather-appropriate animations from a Viam sensor

## Model vijayapt:spotify-viz:spotify-viz

A Viam modular generic service that polls Spotify playback, extracts dominant colors from album art, and drives LED animations on a physical LED box via a dependent Viam generic component.

### Configuration

The following attribute template can be used to configure this model:

**Single account:**
```json
{
  "interval": <float>,
  "cache_path": <string>,
  "led_module": <string>,
  "client_id": <string>,
  "client_secret": <string>,
  "redirect_uri": <string>
}
```

**Multiple accounts:**
```json
{
  "interval": <float>,
  "cache_paths": [<string>, <string>],
  "led_module": <string>,
  "client_id": <string>,
  "client_secret": <string>,
  "redirect_uri": <string>
}
```

#### Attributes

The following attributes are available for this model:

| Name            | Type            | Inclusion                          | Description                                                                 |
|-----------------|-----------------|------------------------------------|-----------------------------------------------------------------------------|
| `interval`      | float           | Required                           | Polling interval in seconds                                                 |
| `cache_path`    | string          | Required (if `cache_paths` not set)| Path for Spotify OAuth token cache (single account)                         |
| `cache_paths`   | list of strings | Required (if `cache_path` not set) | Paths for multiple Spotify OAuth token caches (multi-account with stickiness)|
| `led_module`    | string          | Required                           | Name of the dependent LED generic component                                 |
| `client_id`     | string          | Required                           | Spotify OAuth client ID                                                     |
| `client_secret` | string          | Required                           | Spotify OAuth client secret                                                 |
| `redirect_uri`  | string          | Required                           | Spotify OAuth redirect URI                                                  |

> If both `cache_path` and `cache_paths` are provided, `cache_paths` takes precedence.

#### Example Configuration

**Single account:**
```json
{
  "interval": 5.0,
  "cache_path": "/path/to/.spotify_cache",
  "led_module": "led-box",
  "client_id": "your_client_id",
  "client_secret": "your_client_secret",
  "redirect_uri": "http://localhost:8080/callback"
}
```

**Multiple accounts:**
```json
{
  "interval": 5.0,
  "cache_paths": ["/path/to/.spotify_cache_user1", "/path/to/.spotify_cache_user2"],
  "led_module": "led-box",
  "client_id": "your_client_id",
  "client_secret": "your_client_secret",
  "redirect_uri": "http://localhost:8080/callback"
}
```

### Commands

The module accepts the following commands via `do_command`:

| Command | Description |
|---------|-------------|
| `{"command": "off"}` | Stops the visualization scheduler. Resets account stickiness. |
| `{"command": "on"}`  | Restarts the visualization scheduler. Resets account stickiness. |
| `{"command": "status"}` | Returns `{"active": true/false, "description": "Playing: Song by Artist"}`. Works even when scheduler is stopped. |

### Multi-Account Behavior

When configured with multiple accounts (`cache_paths`):
1. The system scans accounts in config order for one that is actively playing.
2. The first playing account becomes "sticky" — it drives the LEDs until it pauses or stops.
3. When the sticky account pauses/stops, the system rescans all accounts.
4. If no account is playing, spotify-viz does nothing and reports `{"active": false}` — the viz-manager handles fallback.

## Model vijayapt:spotify-viz:default-viz

An always-active default LED animation visualizer. Used as the lowest-priority fallback by the viz-manager.

### Configuration

```json
{
  "led_module": <string>
}
```

| Name | Type | Inclusion | Description |
|------|------|-----------|-------------|
| `led_module` | string | Required | Name of the dependent LED generic component |

### Commands

| Command | Description |
|---------|-------------|
| `{"command": "on"}` | Sends rainbow comet animation to the LED module |
| `{"command": "off"}` | Turns off the LED module |
| `{"command": "status"}` | Always returns `{"active": true, "description": "Default animation"}` |

## Model vijayapt:spotify-viz:viz-manager

A priority-based visualizer orchestrator. Polls visualizer services for status, activates the highest-priority active program, rotates between same-priority programs, and enforces quiet hours.

### Configuration

```json
{
  "interval": <float>,
  "rotation_interval": <float>,
  "led_module": <string>,
  "quiet_hours_start": <int>,
  "quiet_hours_end": <int>,
  "programs": [
    {"name": <string>, "priority": <int>},
    ...
  ]
}
```

| Name | Type | Inclusion | Description |
|------|------|-----------|-------------|
| `interval` | float | Optional (default: 10.0) | How often the manager polls visualizers for status (seconds) |
| `rotation_interval` | float | Optional (default: 1800) | How long a same-tier program stays active before rotating (seconds) |
| `led_module` | string | Required | Name of the dependent LED generic component |
| `quiet_hours_start` | int | Optional (default: 1) | Hour (0-23) when quiet hours begin |
| `quiet_hours_end` | int | Optional (default: 9) | Hour (0-23) when quiet hours end |
| `programs` | list | Required | List of `{"name": string, "priority": int}` entries |

### Priority Model

- Higher `priority` number = checked first (e.g., spotify-viz at priority 10 preempts default-viz at priority 0)
- Within the same priority tier, programs rotate every `rotation_interval` seconds
- When a higher-priority program becomes active, it immediately preempts the current program

### Commands

| Command | Description |
|---------|-------------|
| `{"command": "on"}` | Starts the manager's polling loop |
| `{"command": "off"}` | Stops polling and turns off the current program |
| `{"command": "status"}` | Returns `{"active_program": string, "description": string, "quiet_hours": bool}` |

### Example Configuration

```json
{
  "interval": 10.0,
  "rotation_interval": 1800,
  "led_module": "led-box",
  "quiet_hours_start": 1,
  "quiet_hours_end": 9,
  "programs": [
    {"name": "spotify-viz-1", "priority": 10},
    {"name": "default-rainbow-1", "priority": 0}
  ]
}
```

## Model vijayapt:spotify-viz:weather-viz

A weather-based LED visualizer that polls a Viam weather sensor for condition codes and drives 3 LED strips with weather-appropriate animations. Always reports active (weather is always available), making it a reliable mid-priority program for the viz-manager.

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
| `interval` | float | Required | Polling interval in seconds (how often to check the weather sensor) |
| `led_module` | string | Required | Name of the dependent LED generic component |
| `weather_sensor` | string | Required | Name of the dependent Viam sensor component providing weather readings |

### Weather Sensor Contract

The sensor must return readings with at least:
- `code` (int) — WeatherAPI condition code
- `outside_f` (number) — temperature in Fahrenheit (used for hot/cold color selection)

Optional fields used for status: `condition` (string).

### Weather Animations

Animations are driven by a **2D matrix**: weather category × temperature. The 3 LED rings each serve a role:

- **Ring 0 (outer)** — weather condition color
- **Ring 1 (middle)** — temperature color
- **Ring 2 (inner)** — temperature color (deeper shade)

**Condition × Temperature matrix:**

| | Hot (≥60°F) | Cold (<60°F) |
|---|---|---|
| **Sunny** (1000) | yellow / hot pink / red | yellow / purple / blue |
| **Precipitation** (rain, snow, freezing) | cyan / hot pink / red | cyan / purple / blue |
| **Cloudy** (overcast, fog, mist) | off / hot pink / red | off / purple / blue |

**Special cases** (temperature-independent):

| Category | Ring 0 | Ring 1 | Ring 2 |
|----------|--------|--------|--------|
| **Thunder** ("all of the above") | orange `[255,70,0]` | purple `[150,0,255]` | yellow `[255,220,50]` |
| **Unknown** ("none of the above") | green `[50,250,10]` | hot pink `[255,0,120]` | red `[255,0,5]` |

The LED command is only sent when the weather code or temperature band changes, avoiding redundant updates.

### Commands

| Command | Description |
|---------|-------------|
| `{"command": "on"}` | Starts (or restarts) the weather polling scheduler |
| `{"command": "off"}` | Stops the weather polling scheduler |
| `{"command": "status"}` | Always returns `{"active": true, "description": "<condition>, <temp>F"}` using cached readings |

### Example Configuration

```json
{
  "interval": 60.0,
  "led_module": "led-box",
  "weather_sensor": "weather-1"
}
```
