# Module spotify-viz

This module hosts LED visualizer services for a Viam-managed LED box. Each model drives animations from a different data source.

Currently provided models:
- **spotify-viz** — drives LEDs from Spotify album art colors (supports multi-account stickiness)
- **weather-viz** — (coming soon) weather-based LED visualizer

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
| `{"command": "off"}` | Stops the visualization scheduler and turns off LEDs. Resets account stickiness. |
| `{"command": "on"}`  | Restarts the visualization scheduler. Resets account stickiness. |

### Multi-Account Behavior

When configured with multiple accounts (`cache_paths`):
1. The system scans accounts in config order for one that is actively playing.
2. The first playing account becomes "sticky" — it drives the LEDs until it pauses or stops.
3. When the sticky account pauses/stops, the system rescans all accounts.
4. If no account is playing, a rainbow comet animation is displayed as a fallback.
5. Quiet hours (1am–9am) override all playback and turn LEDs off.

## Model vijayapt:spotify-viz:weather-viz

A weather-based LED visualizer. This model is currently a stub — lifecycle methods are wired up but no real logic is implemented yet.

### Configuration

No required attributes yet. The model accepts an empty config:

```json
{}
```

### Commands

`do_command` is not yet implemented and returns `{"error": "Not implemented"}`.
