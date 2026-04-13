from typing import Any, ClassVar, Dict, Mapping, Optional, Sequence, Tuple
import asyncio
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from io import BytesIO
import requests
import spotipy
from spotipy.oauth2 import SpotifyOAuth
from PIL import Image, ImageDraw, ImageFilter

import colorsys
import random


from typing_extensions import Self
from viam.proto.app.robot import ComponentConfig
from viam.proto.common import ResourceName, ResponseMetadata
from viam.proto.component.camera import GetPropertiesResponse
from viam.resource.base import ResourceBase
from viam.resource.easy_resource import EasyResource
from viam.resource.types import Model, ModelFamily
from viam.components.camera import Camera
from viam.components.generic import Generic as GenericComponent
from viam.media.video import NamedImage, CameraMimeType
from viam.utils import ValueTypes

try:
    from models.led_commands import (
        off_command, find_dependency,
        FX_BREATHE, FX_METEOR, FX_RAINBOW, FX_SOLID,
    )
except ModuleNotFoundError:
    from .led_commands import (
        off_command, find_dependency,
        FX_BREATHE, FX_METEOR, FX_RAINBOW, FX_SOLID,
    )

FX_NAMES = {FX_SOLID: "Solid", FX_BREATHE: "Breathe", FX_RAINBOW: "Rainbow", FX_METEOR: "Meteor"}


def _contrast_color(rgb: tuple) -> tuple:
    r, g, b = rgb
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
    return (0, 0, 0) if luminance > 0.5 else (255, 255, 255)


class SpotifyViz(Camera, EasyResource):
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
    _last_image: bytes | None = None
    _last_track_info: str = ""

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
        min_distance=0.15,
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

        segments = []
        comet_sx = random.randint(80, 180)
        comet_ix = random.randint(124, 255)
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

            seg = {"id": i, "col": [color], "pal": 0}

            if animation_type == "pulse":
                seg["fx"] = FX_BREATHE
                period = random.randint(5, 15)
                # Shorter period = faster breathing; map inversely to sx
                seg["sx"] = max(40, min(255, 260 - (period * 12)))
                seg["ix"] = 255
            else:  # comet
                seg["fx"] = FX_METEOR
                seg["sx"] = comet_sx
                seg["ix"] = comet_ix

            segments.append(seg)

        return {"on": True, "seg": segments}

    async def visualize(self):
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

        # No one is playing — do nothing; the manager will handle fallback
        if playback is None:
            return

        # Extract album art and drive LEDs
        album_image_url = playback["item"]["album"]["images"][1]["url"]
        if album_image_url == self.current_album_image_url:
            return
        self.current_album_image_url = album_image_url

        item = playback.get("item", {})
        track = item.get("name", "Unknown")
        artists = ", ".join(a["name"] for a in item.get("artists", []))
        self._last_track_info = f"{track} — {artists}"

        response = requests.get(album_image_url)
        album_image = Image.open(BytesIO(response.content)).convert("RGB")
        blurred_image = self.blur_image(album_image)
        all_colors = self.get_dominant_colors(blurred_image, num_colors=10)
        dominant_colors = all_colors[:3]
        led_commands = self.generate_do_command(dominant_colors)
        self.logger.info(f"Sending LED command: {led_commands}")

        self._last_image = self._render_debug_image(
            album_image, dominant_colors, all_colors, led_commands,
        )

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
        resource = super().new(config, dependencies)

        resource._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(resource._loop)

        resource._visualization_interval = float(config.attributes["interval"])
        module_name = config.attributes["led_module"]
        resource.logger.info(f"Module name: {module_name}")
        resource.led_module = find_dependency(dependencies, module_name, resource.logger)

        if "cache_paths" in config.attributes:
            resource.cache_paths = list(config.attributes["cache_paths"])
        else:
            resource.cache_paths = [config.attributes["cache_path"]]

        resource.spotify_clients = []
        resource.active_client_index = None
        resource.current_album_image_url = ""

        resource.logger.info(f"Attempting to authenticate with Spotify ({len(resource.cache_paths)} account(s))")
        for path in resource.cache_paths:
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
            resource.spotify_clients.append(client)
        resource.logger.info(f"Successfully authenticated {len(resource.spotify_clients)} Spotify client(s)")

        return resource

    @classmethod
    def validate_config(cls, config: ComponentConfig) -> Tuple[Sequence[str], Sequence[str]]:
        """This method allows you to validate the configuration object received from the machine,
        as well as to return any implicit dependencies based on that `config`.

        Args:
            config (ComponentConfig): The configuration for this resource

        Returns:
            Tuple[Sequence[str], Sequence[str]]: A tuple of implicit and explicit dependencies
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
        return ([config.attributes["led_module"]], [])

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Mapping[str, ValueTypes]:
        """Handle commands to control the visualization."""
        cmd = command.get("command")
        if cmd == "off":
            self._stop_visualization()
            self.active_client_index = None
            return {"status": "success"}
        if cmd == "on":
            self._stop_visualization()
            self.active_client_index = None
            self._start_visualization()
            return {"status": "success"}
        if cmd == "status":
            return self._get_status()
        return {"error": "Unknown command"}

    def _get_status(self) -> Mapping[str, ValueTypes]:
        """Check if any Spotify account is currently playing.
        Works even when the scheduler is stopped — clients stay authenticated."""
        for client in self.spotify_clients:
            try:
                result = client.current_playback(market="US")
                if result and result.get("is_playing", False):
                    item = result.get("item", {})
                    track = item.get("name", "Unknown")
                    artists = ", ".join(a["name"] for a in item.get("artists", []))
                    album_images = item.get("album", {}).get("images", [])
                    album_url = album_images[1]["url"] if len(album_images) > 1 else (album_images[0]["url"] if album_images else "")
                    return {
                        "active": True,
                        "description": f"Playing: {track} by {artists}",
                        "album_url": album_url,
                    }
            except Exception as e:
                self.logger.warning(f"Error checking playback status: {e}")
        return {"active": False, "description": "No playback"}

    def _render_debug_image(
        self, album_image: Image.Image, dominant_colors: list,
        all_colors: list, led_commands: dict,
    ) -> bytes:
        segments = led_commands.get("seg", [])

        album_size = 300
        swatch_area_size = 300
        info_width = 300
        padding = 20
        total_width = album_size + padding + swatch_area_size + padding + info_width
        total_height = max(album_size, swatch_area_size) + 2 * padding
        canvas = Image.new("RGB", (total_width, total_height), (30, 30, 30))
        draw = ImageDraw.Draw(canvas)

        # Left: album art
        resized_album = album_image.resize((album_size, album_size))
        canvas.paste(resized_album, (0, padding))

        # Track info below album
        if self._last_track_info:
            draw.text((4, padding + album_size + 4), self._last_track_info[:50], fill=(200, 200, 200))

        # Center: overlapping color squares (seg 0 largest, seg 2 smallest)
        cx = album_size + padding + swatch_area_size // 2
        cy = padding + swatch_area_size // 2
        sizes = [240, 160, 80]
        for i, size in enumerate(sizes):
            if i < len(dominant_colors):
                color = tuple(int(c) for c in dominant_colors[i])
            else:
                color = (128, 128, 128)
            x0 = cx - size // 2
            y0 = cy - size // 2
            draw.rectangle([x0, y0, x0 + size, y0 + size], fill=color)
            draw.text((x0 + 4, y0 + 2), f"seg {i}", fill=_contrast_color(color))

        # Right: info panel
        info_x = album_size + padding + swatch_area_size + padding
        y = padding

        draw.text((info_x, y), "Segments:", fill=(255, 255, 255))
        y += 20
        for seg in segments:
            fx_name = FX_NAMES.get(seg.get("fx", -1), f"fx={seg.get('fx')}")
            col = seg.get("col", [[0, 0, 0]])[0]
            sx = seg.get("sx", "?")
            ix = seg.get("ix", "?")
            draw.text((info_x, y), f"  [{seg['id']}] {fx_name} sx={sx} ix={ix}", fill=(255, 255, 255))
            y += 18
            draw.text((info_x, y), f"      col={col}", fill=tuple(int(c) for c in col))
            y += 22

        y += 10
        draw.text((info_x, y), f"Colors ({len(all_colors)}):", fill=(255, 255, 255))
        y += 20
        for i, color in enumerate(all_colors[:10]):
            color_tuple = tuple(int(c) for c in color)
            draw.rectangle([info_x, y, info_x + 14, y + 14], fill=color_tuple)
            draw.text((info_x + 20, y), f"[{color[0]}, {color[1]}, {color[2]}]", fill=(200, 200, 200))
            y += 18

        if len(all_colors) > 10:
            draw.text((info_x, y), f"  ...+{len(all_colors) - 10} more", fill=(150, 150, 150))

        buf = BytesIO()
        canvas.save(buf, format="JPEG")
        return buf.getvalue()

    async def get_images(
        self,
        *,
        filter_source_names: Optional[Sequence[str]] = None,
        extra: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Tuple[Sequence[NamedImage], ResponseMetadata]:
        if self._last_image is None:
            placeholder = Image.new("RGB", (300, 100), (30, 30, 30))
            draw = ImageDraw.Draw(placeholder)
            draw.text((10, 40), "No playback yet", fill=(255, 255, 255))
            buf = BytesIO()
            placeholder.save(buf, format="JPEG")
            return ([NamedImage("spotify-viz", buf.getvalue(), CameraMimeType.JPEG)], ResponseMetadata())
        return ([NamedImage("spotify-viz", self._last_image, CameraMimeType.JPEG)], ResponseMetadata())

    async def get_point_cloud(self, *, extra=None, timeout=None, **kwargs):
        raise NotImplementedError("Point cloud not supported")

    async def get_properties(self, *, timeout=None, **kwargs):
        return GetPropertiesResponse()

    async def close(self):
        self._stop_visualization()
        self.active_client_index = None
        self.spotify_clients = []
        if self._loop:
            self._loop.close()
            self._loop = None
