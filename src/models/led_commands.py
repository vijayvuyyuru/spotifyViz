"""Shared LED command constants and dependency helpers used by multiple visualizer resources.

Commands are WLED-native JSON payloads sent via do_command → Shape B passthrough
to POST /json/state on the ESP32.

WLED effect IDs used:
  0  = Solid
  2  = Breathe (pulse)
  12 = Fade
  9  = Rainbow
  28 = Chase (params: sx=speed, ix=width, col=3 colors)
  76 = Meteor (comet with decaying trail)
  110 = Flow (params: sx=speed, ix=zones)
  220 = Comet Cycle (custom; reads cbuf, rotates colors)
  221 = Phased Cycle (custom; reads cbuf, cycles with per-segment phase)

Palette IDs:
  11 = Rainbow
"""

# WLED segment parameter ranges: fx (effect), sx (speed 0-255), ix (intensity 0-255),
# col (up to 3 colors as [[r,g,b],...]), pal (palette ID)

FX_SOLID = 0
FX_BREATHE = 2
FX_FADE = 12
FX_RAINBOW = 9
FX_CHASE = 28
FX_METEOR = 76
FX_FLOW = 110
FX_COMET_CYCLE = 220
FX_PHASED_CYCLE = 221

PAL_RAINBOW = 11

# Firmware caps cbuf at 144 entries (see wled00/json.cpp).
CBUF_MAX_ENTRIES = 144


def find_dependency(dependencies, name, logger=None):
    """Look up a dependency by resource name string, iterating the dict keys.
    Falls back to name matching when the constructed ResourceName key doesn't match."""
    for rn, resource in dependencies.items():
        if rn.name == name:
            return resource
    if logger:
        logger.error(f"Dependency '{name}' not found. Available keys: {[str(rn) for rn in dependencies.keys()]}")
    raise KeyError(f"Dependency '{name}' not found in dependencies")


off_command = {"command": "off"}


def _cbuf(colors):
    """Format a color list as a cbuf payload (list of [r,g,b] ints), capped at 144."""
    out = []
    for rgb in colors[:CBUF_MAX_ENTRIES]:
        r, g, b = rgb
        out.append([int(r) & 0xFF, int(g) & 0xFF, int(b) & 0xFF])
    return out


def comet_cycle_command(segment_id, colors, speed=128):
    """Build a Shape B payload that runs Comet Cycle on one segment.
    Segment receives the color list via cbuf and rotates 1 color-index per tick."""
    return {
        "on": True,
        "seg": [{
            "id": segment_id,
            "fx": FX_COMET_CYCLE,
            "sx": int(speed) & 0xFF,
            "cbuf": _cbuf(colors),
        }],
    }


def phased_cycle_command(segment_id, colors, speed=128, steps=40, phase=0):
    """Build a Shape B payload that runs Phased Cycle on one segment.
    sx = dwell per color, ix = interpolation steps, c1 = phase offset."""
    return {
        "on": True,
        "seg": [{
            "id": segment_id,
            "fx": FX_PHASED_CYCLE,
            "sx": int(speed) & 0xFF,
            "ix": int(steps) & 0xFF,
            "c1": int(phase) & 0xFF,
            "cbuf": _cbuf(colors),
        }],
    }


rainbow_flow_command = {
    "on": True,
    "seg": [
        {"id": 0, "fx": FX_FLOW, "pal": PAL_RAINBOW, "sx": 149, "ix": 138},
        {"id": 1, "fx": FX_FLOW, "pal": PAL_RAINBOW, "sx": 149, "ix": 138},
        {"id": 2, "fx": FX_FLOW, "pal": PAL_RAINBOW, "sx": 149, "ix": 138},
    ],
}
