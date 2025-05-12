from typing import ClassVar, Final, Mapping, Optional, Sequence
import threading
import time
import asyncio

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


class SpotifyViz(Generic, EasyResource):
    # To enable debug-level logging, either run viam-server with the --debug option,
    # or configure your resource/machine to display debug logs.
    MODEL: ClassVar[Model] = Model(
        ModelFamily("vijayapt", "spotify-viz"), "spotify-viz"
    )

    led_module: GenericComponent = None
    cache_path: str = ""
    spotify_client: spotipy.Spotify = None
    current_album_image_url: str = ""

    # Default visualization interval in seconds
    _visualization_thread = None
    _stop_event = threading.Event()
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
        min_brightness=30,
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

            # Skip colors that are too dark (close to black)
            if (
                sum(color) < min_brightness * 3
            ):  # Check if average RGB value is below threshold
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
                    animation_type = random.choice(["pulse", "comet"])
                else:
                    animation_type = "pulse"
            
            command = {
                "set_animation": animation_type,
                "color": color,
                "speed": speed
            }                    
            
            # Set speed based on animation type
            if animation_type == "pulse":
                command["speed"] = 0.001
                command["period"] = random.randint(5, 15)
            else:  # comet
                command["tail_length"] = tail_length
            
            led_commands[str(i)] = command
        return led_commands
    

    async def visualize(self):
        self.logger.info("Visualizing")
        result = self.spotify_client.current_playback(market="US")
        if result is None:
            return
        album_image_url = result["item"]["album"]["images"][1]["url"]
        if album_image_url == self.current_album_image_url:
            return
        self.current_album_image_url = album_image_url
        response = requests.get(album_image_url)
        image = Image.open(BytesIO(response.content))
        blurred_image = self.blur_image(image)
        dominant_colors = self.get_dominant_colors(blurred_image)
        led_commands = self.generate_do_command(dominant_colors)
        
        await self.led_module.do_command(led_commands)
        
    async def _visualization_loop_async(self):
        """Async version of the visualization loop."""
        while not self._stop_event.is_set():
            try:
                self.logger.info("Running visualization loop")
                await self.visualize()
                await asyncio.sleep(self._visualization_interval)
            except Exception as e:
                self.logger.error(f"Error in visualization loop: {e}")
        self.logger.info("Stopped visualization loop")

    def _visualization_loop(self):
        """Background thread that runs the visualization at regular intervals."""
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._visualization_loop_async())

    def _start_visualization_thread(self):
        if (
            self._visualization_thread is None
            or not self._visualization_thread.is_alive()
        ):
            self._stop_event.clear()
            self._visualization_thread = threading.Thread(
                target=self._visualization_loop, daemon=True
            )
            self._visualization_thread.start()
            self.logger.info(
                f"Started visualization thread with interval {self._visualization_interval}s"
            )

    def _stop_visualization_thread(self):
        """Stop the visualization thread if it's running."""
        if self._visualization_thread and self._visualization_thread.is_alive():
            self._stop_event.set()
            self._visualization_thread.join(timeout=10.0)
            if self._loop and self._loop.is_running():
                self._loop.stop()
            self.logger.info("Stopped visualization thread")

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
        if "cache_path" in config.attributes:
            try:
                os.path.exists(config.attributes["cache_path"])
            except (ValueError, TypeError):
                raise ValueError("cache_path must be a valid path")
        else:
            raise ValueError("cache_path must be provided")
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
        """This method allows you to dynamically update your service when it receives a new `config` object.

        Args:
            config (ComponentConfig): The new configuration
            dependencies (Mapping[ResourceName, ResourceBase]): Any dependencies (both implicit and explicit)
        """
        # Stop existing visualization thread if running
        self._stop_visualization_thread()

        # Initialize event loop if not already done
        if self._loop is None:
            self._loop = asyncio.new_event_loop()

        # Update visualization interval from config if provided
        self._visualization_interval = config.attributes["interval"]
        module_name = config.attributes["led_module"]
        self.logger.info(f"Module name: {module_name}")
        self.led_module = dependencies[GenericComponent.get_resource_name(module_name)]
        self.cache_path = config.attributes["cache_path"]
        self.logger.info(f"Attempting to authenticate with Spotify")
        self.spotify_client = spotipy.Spotify(
            auth_manager=SpotifyOAuth(
                scope=[
                    "user-read-currently-playing",
                    "user-read-playback-state",
                    "user-read-private",
                ],
                client_id=config.attributes["client_id"],
                client_secret=config.attributes["client_secret"],
                redirect_uri=config.attributes["redirect_uri"],
                cache_path=self.cache_path,
            )
        )
        self.logger.info(f"Successfully authenticated with Spotify")
        # Start new visualization thread
        self._start_visualization_thread()

        return super().reconfigure(config, dependencies)

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Mapping[str, ValueTypes]:
        """Handle commands to control the visualization thread.

        Args:
            command (Mapping[str, ValueTypes]): The command to execute
            timeout (Optional[float]): Optional timeout for the command
            **kwargs: Additional arguments

        Returns:
            Mapping[str, ValueTypes]: Response containing the status of the command

        Raises:
            ValueError: If an invalid command is received
        """

        action = command["visualize"]
        if not isinstance(action, str):
            self.logger.error("Visualization action must be a string")
            raise ValueError("Visualization action must be a string")

        response = {"status": "success"}

        if action.lower() == "start":
            self._start_visualization_thread()
            response["message"] = "Visualization thread started"
        elif action.lower() == "stop":
            self._stop_visualization_thread()
            response["message"] = "Visualization thread stopped"
        else:
            self.logger.error(f"Invalid visualization action: {action}")
            raise ValueError(f"Invalid visualization action: {action}")

        return response
