"""Shared LED command constants and dependency helpers used by multiple visualizer resources."""


def find_dependency(dependencies, name, logger=None):
    """Look up a dependency by resource name string, iterating the dict keys.
    Falls back to name matching when the constructed ResourceName key doesn't match."""
    for rn, resource in dependencies.items():
        if rn.name == name:
            return resource
    if logger:
        logger.error(f"Dependency '{name}' not found. Available keys: {[str(rn) for rn in dependencies.keys()]}")
    raise KeyError(f"Dependency '{name}' not found in dependencies")

off_command = {
    "0": {
        "set_animation": "solid",
        "color": "black",
        "speed": 1.0,
    },
    "1": {
        "set_animation": "solid",
        "color": "black",
        "speed": 1.0,
    },
    "2": {
        "set_animation": "solid",
        "color": "black",
        "speed": 1.0,
    },
}

rainbow_comet_command = {
    "0": {
        "set_animation": "rainbow_comet",
        "color": "black",
        "speed": 0.001,
        "tail_length": 144,
        "spacing": 5,
    },
    "1": {
        "set_animation": "rainbow_comet",
        "color": "black",
        "speed": 0.001,
        "tail_length": 144,
    },
    "2": {
        "set_animation": "rainbow",
        "color": "black",
        "speed": 0.01,
        "period": 5,
    },
}
