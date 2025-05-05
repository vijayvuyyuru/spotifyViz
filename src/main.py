import asyncio
from viam.module.module import Module
try:
    from models.spotify_viz import SpotifyViz
except ModuleNotFoundError:
    # when running as local module with run.sh
    from .models.spotify_viz import SpotifyViz


if __name__ == '__main__':
    asyncio.run(Module.run_from_registry())
