"""Shared LED command constants and dependency helpers used by multiple visualizer resources.

Commands are WLED-native JSON payloads sent via do_command → Shape B passthrough
to POST /json/state on the ESP32.

WLED effect IDs used:
  0  = Solid
  2  = Breathe (pulse)
  12 = Fade
  9  = Rainbow
  76 = Meteor (comet with decaying trail)

Palette IDs:
  11 = Rainbow
"""

# WLED segment parameter ranges: fx (effect), sx (speed 0-255), ix (intensity 0-255),
# col (up to 3 colors as [[r,g,b],...]), pal (palette ID)

FX_SOLID = 0
FX_BREATHE = 2
FX_FADE = 12
FX_RAINBOW = 9
FX_METEOR = 76

PAL_RAINBOW = 11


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

rainbow_comet_command = {
    "on": True,
    "seg": [
        {"id": 0, "fx": FX_METEOR, "pal": PAL_RAINBOW, "sx": 128, "ix": 255},
        {"id": 1, "fx": FX_METEOR, "pal": PAL_RAINBOW, "sx": 128, "ix": 255},
        {"id": 2, "fx": FX_RAINBOW, "sx": 128},
    ],
}
