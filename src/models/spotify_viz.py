from typing import ClassVar, Mapping, Optional, Sequence
import asyncio
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from io import BytesIO
import requests
import spotipy
from spotipy.oauth2 import SpotifyOAuth
from PIL import Image, ImageFilter

import colorsys
import random


from typing_extensions import Self
from viam.proto.app.robot import ComponentConfig
from viam.proto.common import ResourceName
from viam.resource.base import ResourceBase
from viam.resource.easy_resource import EasyResource
from viam.resource.types import Model, ModelFamily
from viam.services.generic import *
from viam.components.generic import Generic as GenericComponent
from viam.utils import ValueTypes
import os
from datetime import datetime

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


class SpotifyViz(Generic, EasyResource):
    # To enable debug-level logging, either run viam-server with the --debug option,
    # or configure your resource/machine to display debug logs.
    MODEL: ClassVar[Model] = Model(
        ModelFamily("vijayapt", "spotify-viz"), "spotify-viz"
    )

    led_module: GenericComponent = None
    cache_paths: list = []
    spotify_clients: list = []
    active_client_index: int | None = None
    current_album_image_url: str = ""

    _scheduler = None
    _visualization_interval = 5.0
    _loop = None

    def blur_image(self, image: Image.Image, blur_radius: float = 3.0) -> Image.Image:
        return image.filter(ImageFilter.GaussianBlur(radius=blur_radius))

    def gamma_correction(self, color, gamma=2.2):
        return int(pow(color / 255.0, gamma) * 255 + 0.5)

    def enhance_colors(self, colors, saturation_factor=2.0, value_factor=1.5):
        enhanced_colors = []
        for color in colors:
            # Convert RGB to HSV
            r, g, b = [x / 255.0 for x in color]
            h, s, v = colorsys.rgb_to_hsv(r, g, b)

            # Increase saturation and value
            s = min(1.0, s * saturation_factor)
            v = min(1.0, v * value_factor)

            # Convert back to RGB
            r, g, b = colorsys.hsv_to_rgb(h, s, v)
            enhanced_color = [self.gamma_correction(x * 255) for x in [r, g, b]]
            enhanced_colors.append(enhanced_color)

        return enhanced_colors

    def color_distance(self, color1, color2):
        # Convert RGB to HSV for better color distance calculation
        hsv1 = colorsys.rgb_to_hsv(color1[0] / 255, color1[1] / 255, color1[2] / 255)
        hsv2 = colorsys.rgb_to_hsv(color2[0] / 255, color2[1] / 255, color2[2] / 255)

        # Calculate weighted distance in HSV space
        h_diff = min(abs(hsv1[0] - hsv2[0]), 1 - abs(hsv1[0] - hsv2[0])) * 2
        s_diff = abs(hsv1[1] - hsv2[1])
        v_diff = abs(hsv1[2] - hsv2[2])

        # Weight hue more heavily than saturation and value
        return h_diff * 0.6 + s_diff * 0.2 + v_diff * 0.2

    def get_dominant_colors(
        self,
        pil_img: Image.Image,
        palette_size=32,
        num_colors=3,
        min_distance=0.2,
        min_value=0.15,
    ):
        # Resize image to speed up processing
        img = pil_img.copy()
        img.thumbnail((100, 100))

        # Reduce colors (uses k-means internally)
        paletted = img.convert("P", palette=Image.ADAPTIVE, colors=palette_size)

        # Find the color that occurs most often
        palette = paletted.getpalette()
        color_counts = sorted(paletted.getcolors(), reverse=True)

        dominant_colors = []
        for count, palette_index in color_counts:
            color = palette[palette_index * 3 : palette_index * 3 + 3]

            # Skip colors that are too dark: convert to HSV and ignore if V < 15%
            r, g, b = (c / 255.0 for c in color)
            _, _, v = colorsys.rgb_to_hsv(r, g, b)
            if v < min_value:
                continue

            # Check if this color is sufficiently different from already selected colors
            if not dominant_colors or all(
                self.color_distance(color, existing_color) > min_distance
                for existing_color in dominant_colors
            ):
                dominant_colors.append(color)
                if len(dominant_colors) == num_colors:
                    break

        return dominant_colors

    def generate_do_command(self, enhanced_colors: list):
        should_comet = False
        if len(enhanced_colors) < 3:
            if len(enhanced_colors) == 0:
                enhanced_colors.append([255, 255, 255])
            if len(enhanced_colors) <= 1:
                should_comet = True
            most_common_color = enhanced_colors[0]

            while len(enhanced_colors) < 3:
                enhanced_colors.append(most_common_color)

        led_commands = {}
        speed = random.uniform(0.001, 0.005)
        tail_length = random.randint(70, 144)
        for i, color in enumerate(enhanced_colors):
            # Randomly choose between pulse and comet
            if should_comet:
                animation_type = "comet"
            else:
                if i == 0:
                    animation_type = "pulse"
                elif i == 1:
                    animation_type = random.choice(["pulse", "pulse", "comet"])
                else:
                    animation_type = "pulse"

            command = {"set_animation": animation_type, "color": color, "speed": speed}

            # Set speed based on animation type
            if animation_type == "pulse":
                command["speed"] = 0.001
                command["period"] = random.randint(5, 15)
            else:  # comet
                command["tail_length"] = tail_length

            led_commands[str(i)] = command
        return led_commands

    async def visualize(self):
        # Check if current time is between 1am and 9am
        current_hour = datetime.now().hour
        if 1 <= current_hour < 9:
            await self.led_module.do_command(off_command)
            return

        playback = None

        # If we have a sticky client, check it first
        if self.active_client_index is not None:
            try:
                result = self.spotify_clients[self.active_client_index].current_playback(market="US")
                if result and result.get("is_playing", False):
                    playback = result
                else:
                    self.logger.info(f"Sticky client {self.active_client_index} no longer playing, releasing")
                    self.active_client_index = None
            except Exception as e:
                self.logger.warning(f"Error polling sticky client {self.active_client_index}: {e}")
                self.active_client_index = None

        # No sticky client — scan all clients for one that's playing
        if self.active_client_index is None:
            for i, client in enumerate(self.spotify_clients):
                try:
                    result = client.current_playback(market="US")
                    if result and result.get("is_playing", False):
                        self.active_client_index = i
                        self.logger.info(f"Client {i} is now the active (sticky) client")
                        playback = result
                        break
                except Exception as e:
                    self.logger.warning(f"Error polling client {i}: {e}")

        # No one is playing — show rainbow comet fallback
        if playback is None:
            if self.current_album_image_url != "rainbow_comet":
                await self.led_module.do_command(rainbow_comet_command)
                self.current_album_image_url = "rainbow_comet"
            return

        # Extract album art and drive LEDs
        album_image_url = playback["item"]["album"]["images"][1]["url"]
        if album_image_url == self.current_album_image_url:
            return
        self.current_album_image_url = album_image_url
        response = requests.get(album_image_url)
        image = Image.open(BytesIO(response.content))
        blurred_image = self.blur_image(image)
        dominant_colors = self.get_dominant_colors(blurred_image)
        enhanced_colors = self.enhance_colors(dominant_colors)
        led_commands = self.generate_do_command(enhanced_colors)

        await self.led_module.do_command(led_commands)

    def _start_visualization(self):
        """Start the visualization scheduler."""
        if self._scheduler is None:
            self._scheduler = AsyncIOScheduler()
            self._scheduler.add_job(
                self.visualize,
                trigger=IntervalTrigger(seconds=int(self._visualization_interval)),
                id="visualization_job",
            )
            self._scheduler.start()
            self.logger.info(
                f"Started visualization scheduler with interval {int(self._visualization_interval)}s"
            )

    def _stop_visualization(self):
        """Stop the visualization scheduler."""
        if self._scheduler is not None:
            self._scheduler.remove_job("visualization_job")
            self._scheduler.shutdown()
            self._scheduler = None
            self.current_album_image_url = ""
            self.logger.info("Stopped visualization scheduler")

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> Self:
        """This method creates a new instance of this Generic service.
        The default implementation sets the name from the `config` parameter and then calls `reconfigure`.

        Args:
            config (ComponentConfig): The configuration for this resource
            dependencies (Mapping[ResourceName, ResourceBase]): The dependencies (both implicit and explicit)

        Returns:
            Self: The resource
        """
        return super().new(config, dependencies)

    @classmethod
    def validate_config(cls, config: ComponentConfig) -> Sequence[str]:
        """This method allows you to validate the configuration object received from the machine,
        as well as to return any implicit dependencies based on that `config`.

        Args:
            config (ComponentConfig): The configuration for this resource

        Returns:
            Sequence[str]: A list of implicit dependencies
        """
        if "interval" in config.attributes:
            try:
                float(config.attributes["interval"])
                if float(config.attributes["interval"]) <= 0:
                    raise ValueError("interval must be greater than 0")
            except (ValueError, TypeError):
                raise ValueError("interval must be a float")
        else:
            raise ValueError("interval must be provided")
        if "cache_paths" in config.attributes:
            paths = list(config.attributes["cache_paths"])
            if len(paths) == 0:
                raise ValueError("cache_paths must contain at least one path")
            for p in paths:
                if not isinstance(p, str) or not p.strip():
                    raise ValueError("each entry in cache_paths must be a non-empty string")
        elif "cache_path" in config.attributes:
            if not isinstance(config.attributes["cache_path"], str) or not config.attributes["cache_path"].strip():
                raise ValueError("cache_path must be a non-empty string")
        else:
            raise ValueError("cache_path or cache_paths must be provided")
        if "led_module" not in config.attributes:
            raise ValueError("led_module must be provided")
        if "client_id" not in config.attributes:
            raise ValueError("client_id must be provided")
        if "client_secret" not in config.attributes:
            raise ValueError("client_secret must be provided")
        if "redirect_uri" not in config.attributes:
            raise ValueError("redirect_uri must be provided")
        return [config.attributes["led_module"]]

    def reconfigure(
        self, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ):
        """This method allows you to dynamically update your service when it receives a new `config` object."""
        self._stop_visualization()

        # Initialize event loop if not already done
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)

        # Update visualization interval from config if provided
        self._visualization_interval = float(config.attributes["interval"])
        module_name = config.attributes["led_module"]
        self.logger.info(f"Module name: {module_name}")
        self.led_module = dependencies[GenericComponent.get_resource_name(module_name)]
        if "cache_paths" in config.attributes:
            self.cache_paths = list(config.attributes["cache_paths"])
        else:
            self.cache_paths = [config.attributes["cache_path"]]

        self.spotify_clients = []
        self.active_client_index = None
        self.current_album_image_url = ""

        self.logger.info(f"Attempting to authenticate with Spotify ({len(self.cache_paths)} account(s))")
        for path in self.cache_paths:
            client = spotipy.Spotify(
                auth_manager=SpotifyOAuth(
                    scope=[
                        "user-read-currently-playing",
                        "user-read-playback-state",
                        "user-read-private",
                    ],
                    client_id=config.attributes["client_id"],
                    client_secret=config.attributes["client_secret"],
                    redirect_uri=config.attributes["redirect_uri"],
                    cache_path=path,
                )
            )
            self.spotify_clients.append(client)
        self.logger.info(f"Successfully authenticated {len(self.spotify_clients)} Spotify client(s)")
        # Start new visualization
        self._start_visualization()

        return super().reconfigure(config, dependencies)

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Mapping[str, ValueTypes]:
        """Handle commands to control the visualization."""
        if command["command"] == "off":
            self._stop_visualization()
            self.active_client_index = None
            return {"status": "success"}
        if command["command"] == "on":
            self._stop_visualization()
            self.active_client_index = None
            self._start_visualization()
            return {"status": "success"}
        return {"error": "Not implemented"}

    async def close(self):
        self._stop_visualization()
        self.active_client_index = None
        self.spotify_clients = []
        self._loop.close()
        self._loop = None
