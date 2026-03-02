"""Shared LED command constants used by multiple visualizer resources."""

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
