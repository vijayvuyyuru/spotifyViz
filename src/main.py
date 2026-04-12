import asyncio
from viam.module.module import Module
try:
    from models.spotify_viz import SpotifyViz
except ModuleNotFoundError:
    from .models.spotify_viz import SpotifyViz

try:
    from models.weather_viz import WeatherViz
except ModuleNotFoundError:
    from .models.weather_viz import WeatherViz

try:
    from models.default_viz import DefaultViz
except ModuleNotFoundError:
    from .models.default_viz import DefaultViz

try:
    from models.viz_manager import VizManager
except ModuleNotFoundError:
    from .models.viz_manager import VizManager

try:
    from models.debug_camera import DebugCamera
except ModuleNotFoundError:
    from .models.debug_camera import DebugCamera


if __name__ == '__main__':
    asyncio.run(Module.run_from_registry())
