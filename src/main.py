import asyncio
from viam.module.module import Module
try:
    from models.spotify_viz import SpotifyViz
except ModuleNotFoundError:
    # when running as local module with run.sh
    from .models.spotify_viz import SpotifyViz

try:
    from models.weather_viz import WeatherViz
except ModuleNotFoundError:
    from .models.weather_viz import WeatherViz


if __name__ == '__main__':
    asyncio.run(Module.run_from_registry())
