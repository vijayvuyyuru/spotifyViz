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
import math
import random
import threading
import time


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
from viam.errors import NoCaptureToStoreError
from viam.utils import ValueTypes, from_dm_from_extra

try:
    from models.led_commands import (
        off_command, find_dependency,
        FX_CHASE, FX_SOLID,
    )
except ModuleNotFoundError:
    from .led_commands import (
        off_command, find_dependency,
        FX_CHASE, FX_SOLID,
    )

FX_NAMES = {FX_SOLID: "Solid", FX_CHASE: "Chase"}


def _contrast_color(rgb: tuple) -> tuple:
    r, g, b = rgb
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
    return (0, 0, 0) if luminance > 0.5 else (255, 255, 255)


class RotationAnimator:
    """Runs a background thread that rotates sACN ring data by 1 LED per tick.

    Each tick shifts all 3 rings forward (or backward if reverse=True) by 1 pixel,
    then sends the frame via do_command on the main event loop.

    Uses a `stopped` flag checked at coroutine execution time (on the main event loop)
    to prevent stale frames from executing after stop() is called. Since visualize()
    also runs on the main event loop, the flag check and effect commands are serialized.
    """

    def __init__(self, led_module, rings_data: list, fps: float, reverse: bool,
                 pixel_offset: int, main_loop, logger):
        self._led_module = led_module
        self._rings = [list(ring) for ring in rings_data]
        self._fps = fps
        self._reverse = reverse
        self._pixel_offset = pixel_offset
        self._main_loop = main_loop
        self._logger = logger
        self._stop_event = threading.Event()
        self._stopped = False  # checked on the main event loop at execution time
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _advance(self):
        """Shift each ring by 1 pixel."""
        for ring in self._rings:
            if self._reverse:
                ring.insert(0, ring.pop())
            else:
                ring.append(ring.pop(0))

    def _build_frame(self) -> dict:
        flats = {}
        for i, ring in enumerate(self._rings):
            data = list(ring)
            offset = self._pixel_offset % len(data)
            data = data[offset:] + data[:offset]
            flat = []
            for r, g, b in data:
                flat.extend([r, g, b])
            flats[str(i)] = flat
        return {"command": "frame", "rings": flats}

    async def _guarded_send(self, frame):
        """Send a frame only if the animator hasn't been stopped.
        Runs on the main event loop, so this check is serialized with visualize()."""
        if self._stopped:
            return
        await self._led_module.do_command(frame)

    def _run(self):
        interval = 1.0 / self._fps
        frame_count = 0
        while not self._stop_event.is_set():
            tick_start = time.monotonic()

            build_start = time.monotonic()
            self._advance()
            frame = self._build_frame()
            build_dur = time.monotonic() - build_start

            send_start = time.monotonic()
            try:
                future = asyncio.run_coroutine_threadsafe(
                    self._guarded_send(frame),
                    self._main_loop,
                )
                future.result(timeout=5.0)
            except Exception as e:
                if not self._stopped:
                    self._logger.warning(f"Rotation frame send error: {e}")
            send_dur = time.monotonic() - send_start

            total_dur = time.monotonic() - tick_start
            frame_count += 1
            # Parseable format: FRAME_TIMING,type,frame,build_ms,send_ms,total_ms,target_ms
            self._logger.debug(
                f"FRAME_TIMING,rotation,{frame_count},{build_dur*1000:.2f},{send_dur*1000:.2f},{total_dur*1000:.2f},{interval*1000:.2f}"
            )

            self._stop_event.wait(interval)

    def update_rings(self, rings_data: list):
        """Replace ring data (called when album changes)."""
        for i in range(len(self._rings)):
            self._rings[i] = list(rings_data[i])

    def stop(self):
        # Set stopped flag FIRST — any pending coroutine on the main event loop
        # will see this before executing, since visualize() runs on the same loop.
        self._stopped = True
        self._stop_event.set()
        self._thread.join(timeout=2.0)


class ColorCycleAnimator:
    """Cycles dominant colors across 3 rings via sACN frames.

    Each ring is offset by one position in the color list. Colors smoothly
    interpolate over configurable steps and transition time. Uses the same
    guarded send pattern as RotationAnimator for safe shutdown.
    """

    def __init__(self, led_module, colors: list, steps: int, transition_time: float,
                 strip_length: int, main_loop, logger):
        self._led_module = led_module
        self._colors = list(colors)
        self._steps = steps
        self._transition_time = transition_time
        self._strip_length = strip_length
        self._main_loop = main_loop
        self._logger = logger
        self._stop_event = threading.Event()
        self._stopped = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    @staticmethod
    def _lerp_color(c1, c2, t):
        return [int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3)]

    def _make_solid_ring(self, color):
        flat = []
        for _ in range(self._strip_length):
            flat.extend(color)
        return flat

    async def _guarded_send(self, frame):
        if self._stopped:
            return
        await self._led_module.do_command(frame)

    def _run(self):
        num_colors = len(self._colors)
        sleep_time = self._transition_time / self._steps
        offset = 0

        frame_count = 0
        while not self._stop_event.is_set():
            for step in range(self._steps):
                if self._stop_event.is_set():
                    return
                tick_start = time.monotonic()

                build_start = time.monotonic()
                t = step / self._steps
                rings = {}
                for ring in range(3):
                    idx = (offset + ring) % num_colors
                    next_idx = (idx + 1) % num_colors
                    color = self._lerp_color(
                        self._colors[idx], self._colors[next_idx], t
                    )
                    rings[str(ring)] = self._make_solid_ring(color)
                frame = {"command": "frame", "rings": rings}
                build_dur = time.monotonic() - build_start

                send_start = time.monotonic()
                try:
                    future = asyncio.run_coroutine_threadsafe(
                        self._guarded_send(frame),
                        self._main_loop,
                    )
                    future.result(timeout=5.0)
                except Exception as e:
                    if not self._stopped:
                        self._logger.warning(f"Color cycle send error: {e}")
                send_dur = time.monotonic() - send_start

                total_dur = time.monotonic() - tick_start
                frame_count += 1
                self._logger.debug(
                    f"FRAME_TIMING,color_cycle,{frame_count},{build_dur*1000:.2f},{send_dur*1000:.2f},{total_dur*1000:.2f},{sleep_time*1000:.2f}"
                )

                self._stop_event.wait(sleep_time)
            offset = (offset + 1) % num_colors

    def update_colors(self, colors: list):
        self._colors = list(colors)

    def stop(self):
        self._stopped = True
        self._stop_event.set()
        self._thread.join(timeout=2.0)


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
    _last_captured_image: bytes | None = None  # tracks what was last returned for data capture
    _last_track_info: str = ""

    # sACN per-pixel mode — auto-enabled when dominant colors >= threshold
    _sacn_color_threshold: int = 5
    _pixel_offset: int = 0
    _strip_length: int = 144
    _reverse_strip: bool = False
    _sacn_fps: float = 30.0
    _sacn_saturation: float = 1.5
    _sacn_gamma: float = 2.2
    _color_cycle_steps: int = 40
    _color_cycle_time: float = 1.0
    _animator: RotationAnimator | ColorCycleAnimator | None = None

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

    def get_raw_palette(self, pil_img: Image.Image, palette_size=32):
        """Return the full k-means palette sorted by frequency, before any filtering."""
        img = pil_img.copy()
        img.thumbnail((100, 100))
        paletted = img.convert("P", palette=Image.ADAPTIVE, colors=palette_size)
        palette = paletted.getpalette()
        color_counts = sorted(paletted.getcolors(), reverse=True)
        raw = []
        for count, palette_index in color_counts:
            color = palette[palette_index * 3 : palette_index * 3 + 3]
            raw.append((color, count))
        return raw

    def generate_do_command(self, dominant_colors: list):
        """Generate a Chase effect command — one color per ring."""
        while len(dominant_colors) < 3:
            dominant_colors.append(dominant_colors[0] if dominant_colors else [255, 255, 255])

        sx = random.randint(100, 180)
        ix = random.randint(80, 180)

        segments = []
        for i, color in enumerate(dominant_colors[:3]):
            segments.append({
                "id": i,
                "fx": FX_CHASE,
                "col": [color, [0, 0, 0], [0, 0, 0]],
                "pal": 0,
                "sx": sx,
                "ix": ix,
            })

        return {"on": True, "seg": segments}

    def _sample_circular_slices(self, image: Image.Image) -> list:
        """Sample the album image as 3 concentric rings of pie-slice sectors.

        Divides the circular area into 3 rings (outer, middle, inner) and
        strip_length angular sectors. Returns a list of 3 lists of (R, G, B)
        tuples — index 0 is the outer ring (universe 1), index 2 is the
        innermost ring (universe 3).
        """
        img = image.copy()
        sample_size = 150
        img = img.resize((sample_size, sample_size))
        size = sample_size
        pixels = img.load()
        cx, cy = size / 2, size / 2
        radius = size / 2

        num_rings = 3
        sector_angle = 2 * math.pi / self._strip_length

        # totals[ring][sector] = [r, g, b], counts[ring][sector] = int
        totals = [[[0, 0, 0] for _ in range(self._strip_length)] for _ in range(num_rings)]
        counts = [[0] * self._strip_length for _ in range(num_rings)]

        for y in range(size):
            for x in range(size):
                dx = x - cx
                dy = y - cy
                dist = math.sqrt(dx * dx + dy * dy)
                if dist > radius:
                    continue

                # Determine which ring: 0=outer, 1=middle, 2=inner
                ring_frac = dist / radius  # 0.0 (center) to 1.0 (edge)
                if ring_frac < 1.0 / 3:
                    ring = 2  # inner
                elif ring_frac < 2.0 / 3:
                    ring = 1  # middle
                else:
                    ring = 0  # outer

                angle = math.atan2(dy, dx) % (2 * math.pi)
                sector = int(angle / sector_angle)
                if sector >= self._strip_length:
                    sector = self._strip_length - 1

                r, g, b = pixels[x, y][:3]
                totals[ring][sector][0] += r
                totals[ring][sector][1] += g
                totals[ring][sector][2] += b
                counts[ring][sector] += 1

        result = []
        for ring in range(num_rings):
            ring_data = []
            for i in range(self._strip_length):
                if counts[ring][i] > 0:
                    ring_data.append((
                        totals[ring][i][0] // counts[ring][i],
                        totals[ring][i][1] // counts[ring][i],
                        totals[ring][i][2] // counts[ring][i],
                    ))
                else:
                    ring_data.append((0, 0, 0))
            result.append(ring_data)
        return result

    def _enhance_pixels(self, rings_data: list, saturation_factor=1.5, gamma=2.2) -> list:
        """Boost saturation and apply gamma correction to all pixels across all rings."""
        enhanced = []
        for ring in rings_data:
            enhanced_ring = []
            for r, g, b in ring:
                h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
                s = min(1.0, s * saturation_factor)
                r2, g2, b2 = colorsys.hsv_to_rgb(h, s, v)
                # Gamma correction
                r2 = int(pow(r2, gamma) * 255 + 0.5)
                g2 = int(pow(g2, gamma) * 255 + 0.5)
                b2 = int(pow(b2, gamma) * 255 + 0.5)
                enhanced_ring.append((r2, g2, b2))
            enhanced.append(enhanced_ring)
        return enhanced

    def _apply_strip_transform(self, pixel_data: list) -> list:
        """Apply reverse and offset to a single ring's pixel data."""
        data = list(pixel_data)
        if self._reverse_strip:
            data = list(reversed(data))
        offset = self._pixel_offset % len(data)
        data = data[offset:] + data[:offset]
        return data

    def _build_frame_command(self, rings_data: list) -> dict:
        """Build a Shape C sACN frame command from 3 rings of pixel data.

        rings_data[0] = outer ring (universe 1)
        rings_data[1] = middle ring (universe 2)
        rings_data[2] = inner ring (universe 3)
        """
        flats = {}
        for i, ring in enumerate(rings_data):
            transformed = self._apply_strip_transform(ring)
            flat = []
            for r, g, b in transformed:
                flat.extend([r, g, b])
            flats[str(i)] = flat

        return {
            "command": "frame",
            "rings": flats,
        }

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

        # No one is playing — stop the animator if running, let the manager handle fallback
        if playback is None:
            if self._animator is not None:
                self._animator.stop()
                self._animator = None
                self.current_album_image_url = ""  # force re-process on resume
                self.logger.info("Stopped rotation animator — no playback")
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

        # Extract colors to decide which mode to use
        blurred_image = self.blur_image(album_image)
        raw_palette = self.get_raw_palette(blurred_image)
        all_colors = self.get_dominant_colors(blurred_image, num_colors=10)
        use_sacn = len(all_colors) >= self._sacn_color_threshold

        if use_sacn:
            # Many colors — pixel rotation via sACN
            # Stop color cycle animator if switching from few-color mode
            if self._animator is not None and not isinstance(self._animator, RotationAnimator):
                self._animator.stop()
                self._animator = None
                self.logger.info("Stopped animator — switching to pixel rotation")

            self.logger.info(f"Using pixel rotation mode ({len(all_colors)} colors >= {self._sacn_color_threshold} threshold)")
            rings_data = self._sample_circular_slices(album_image)
            rings_data = self._enhance_pixels(rings_data, self._sacn_saturation, self._sacn_gamma)
            self._last_image = self._render_sacn_debug_image(album_image, rings_data, raw_palette)

            if self._animator is not None and isinstance(self._animator, RotationAnimator):
                self._animator.update_rings(rings_data)
                self.logger.info("Updated rotation rings for new album")
            else:
                self._animator = RotationAnimator(
                    led_module=self.led_module,
                    rings_data=rings_data,
                    fps=self._sacn_fps,
                    reverse=self._reverse_strip,
                    pixel_offset=self._pixel_offset,
                    main_loop=asyncio.get_event_loop(),
                    logger=self.logger,
                )
                self.logger.info(f"Started rotation animator at {self._sacn_fps} fps")
        else:
            # Few colors — 75% color cycle, 25% Chase effect
            use_color_cycle = random.random() < 0.75

            # Stop rotation animator if switching from sACN mode
            if self._animator is not None and not isinstance(self._animator, ColorCycleAnimator):
                self._animator.stop()
                self._animator = None
                self.logger.info("Stopped animator — switching from pixel rotation")

            if use_color_cycle:
                dominant_colors = all_colors[:3]
                while len(dominant_colors) < 3:
                    dominant_colors.append(dominant_colors[0] if dominant_colors else [255, 255, 255])

                self.logger.info(f"Using color cycle mode ({len(all_colors)} colors, {self._color_cycle_steps} steps, {self._color_cycle_time}s)")
                self._last_image = self._render_color_cycle_debug_image(album_image, dominant_colors, all_colors, raw_palette)

                if self._animator is not None and isinstance(self._animator, ColorCycleAnimator):
                    self._animator.update_colors(dominant_colors)
                    self.logger.info("Updated color cycle colors for new album")
                else:
                    self._animator = ColorCycleAnimator(
                        led_module=self.led_module,
                        colors=dominant_colors,
                        steps=self._color_cycle_steps,
                        transition_time=self._color_cycle_time,
                        strip_length=self._strip_length,
                        main_loop=asyncio.get_event_loop(),
                        logger=self.logger,
                    )
                    self.logger.info(f"Started color cycle animator ({self._color_cycle_steps} steps, {self._color_cycle_time}s)")
            else:
                # 25% chance — Chase effect via WLED HTTP
                if self._animator is not None:
                    self._animator.stop()
                    self._animator = None
                    self.logger.info("Stopped animator — switching to Chase effect")

                self.logger.info(f"Using Chase effect ({len(all_colors)} colors < {self._sacn_color_threshold} threshold)")
                dominant_colors = all_colors[:3]
                led_commands = self.generate_do_command(dominant_colors)
                self.logger.info(f"Sending LED command: {led_commands}")
                self._last_image = self._render_debug_image(
                    album_image, dominant_colors, all_colors, led_commands, raw_palette,
                )
                try:
                    await self.led_module.do_command(led_commands)
                except Exception as e:
                    self.logger.warning(f"Error sending LED command: {e}")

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
        """Stop the visualization scheduler and rotation animator."""
        if self._animator is not None:
            self._animator.stop()
            self._animator = None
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

        resource._sacn_color_threshold = int(config.attributes["sacn_color_threshold"]) if "sacn_color_threshold" in config.attributes else 5
        resource._pixel_offset = int(config.attributes["pixel_offset"]) if "pixel_offset" in config.attributes else 0
        resource._strip_length = int(config.attributes["strip_length"]) if "strip_length" in config.attributes else 144
        resource._reverse_strip = bool(config.attributes["reverse_strip"]) if "reverse_strip" in config.attributes else False
        resource._sacn_fps = float(config.attributes["sacn_fps"]) if "sacn_fps" in config.attributes else 30.0
        resource._sacn_saturation = float(config.attributes["sacn_saturation"]) if "sacn_saturation" in config.attributes else 1.5
        resource._sacn_gamma = float(config.attributes["sacn_gamma"]) if "sacn_gamma" in config.attributes else 2.2
        resource._color_cycle_steps = int(config.attributes["color_cycle_steps"]) if "color_cycle_steps" in config.attributes else 40
        resource._color_cycle_time = float(config.attributes["color_cycle_time"]) if "color_cycle_time" in config.attributes else 1.0

        resource.spotify_clients = []
        resource.active_client_index = None
        resource.current_album_image_url = ""
        resource._animator = None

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
            self._last_image = None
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

    @staticmethod
    def _draw_raw_palette(draw, raw_palette: list, x: int, y: int, max_entries: int = 32) -> int:
        """Draw the raw k-means palette with pixel counts. Returns the y position after drawing."""
        draw.text((x, y), f"Raw palette ({len(raw_palette)} entries):", fill=(255, 255, 255))
        y += 18
        for i, (color, count) in enumerate(raw_palette[:max_entries]):
            color_tuple = tuple(int(c) for c in color)
            draw.rectangle([x, y, x + 12, y + 12], fill=color_tuple)
            draw.text((x + 18, y), f"[{color[0]:3d},{color[1]:3d},{color[2]:3d}] n={count}", fill=(180, 180, 180))
            y += 15
        if len(raw_palette) > max_entries:
            draw.text((x, y), f"  ...+{len(raw_palette) - max_entries} more", fill=(150, 150, 150))
            y += 15
        return y

    def _render_debug_image(
        self, album_image: Image.Image, dominant_colors: list,
        all_colors: list, led_commands: dict, raw_palette: list = None,
    ) -> bytes:
        segments = led_commands.get("seg", [])

        album_size = 300
        swatch_area_size = 300
        info_width = 300
        padding = 20
        palette_height = 520 if raw_palette else 0
        total_width = album_size + padding + swatch_area_size + padding + info_width
        total_height = max(album_size, swatch_area_size) + 2 * padding + palette_height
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

        if raw_palette:
            palette_y = max(album_size, swatch_area_size) + 2 * padding
            self._draw_raw_palette(draw, raw_palette, padding, palette_y)

        buf = BytesIO()
        canvas.save(buf, format="JPEG")
        return buf.getvalue()

    def _render_color_cycle_debug_image(self, album_image: Image.Image, cycle_colors: list, all_colors: list, raw_palette: list = None) -> bytes:
        album_size = 300
        swatch_area_size = 300
        info_width = 300
        padding = 20
        palette_height = 520 if raw_palette else 0
        total_width = album_size + padding + swatch_area_size + padding + info_width
        total_height = max(album_size, swatch_area_size) + 2 * padding + palette_height
        canvas = Image.new("RGB", (total_width, total_height), (30, 30, 30))
        draw = ImageDraw.Draw(canvas)

        # Left: album art
        resized_album = album_image.resize((album_size, album_size))
        canvas.paste(resized_album, (0, padding))

        if self._last_track_info:
            draw.text((4, padding + album_size + 4), self._last_track_info[:50], fill=(200, 200, 200))

        # Center: 3 concentric rings showing the cycling colors
        cx = album_size + padding + swatch_area_size // 2
        cy = padding + swatch_area_size // 2
        ring_radii = [120, 80, 40]
        ring_widths = [35, 35, 35]
        for i, (r, w) in enumerate(zip(ring_radii, ring_widths)):
            if i < len(cycle_colors):
                color = tuple(int(c) for c in cycle_colors[i])
            else:
                color = (128, 128, 128)
            for offset in range(-w // 2, w // 2):
                draw.ellipse(
                    [cx - r - offset, cy - r - offset, cx + r + offset, cy + r + offset],
                    outline=color,
                )
            draw.text((cx - 15, cy - r - 5), f"seg {i}", fill=_contrast_color(color))

        draw.text((cx - 35, cy - 8), "Color Cycle", fill=(200, 200, 200))

        # Right: info panel
        info_x = album_size + padding + swatch_area_size + padding
        y = padding

        draw.text((info_x, y), "Mode: Color Cycle", fill=(255, 255, 255))
        y += 22
        draw.text((info_x, y), f"Steps: {self._color_cycle_steps}", fill=(200, 200, 200))
        y += 18
        draw.text((info_x, y), f"Transition: {self._color_cycle_time}s", fill=(200, 200, 200))
        y += 18
        draw.text((info_x, y), f"Cycle colors: {len(cycle_colors)}", fill=(200, 200, 200))
        y += 30

        draw.text((info_x, y), "Cycle palette:", fill=(255, 255, 255))
        y += 20
        for i, color in enumerate(cycle_colors):
            color_tuple = tuple(int(c) for c in color)
            draw.rectangle([info_x, y, info_x + 14, y + 14], fill=color_tuple)
            draw.text((info_x + 20, y), f"[{color[0]}, {color[1]}, {color[2]}]", fill=(200, 200, 200))
            y += 18

        y += 10
        draw.text((info_x, y), f"All colors ({len(all_colors)}):", fill=(255, 255, 255))
        y += 20
        for i, color in enumerate(all_colors[:10]):
            color_tuple = tuple(int(c) for c in color)
            draw.rectangle([info_x, y, info_x + 14, y + 14], fill=color_tuple)
            draw.text((info_x + 20, y), f"[{color[0]}, {color[1]}, {color[2]}]", fill=(200, 200, 200))
            y += 18

        if raw_palette:
            palette_y = max(album_size, swatch_area_size) + 2 * padding
            self._draw_raw_palette(draw, raw_palette, padding, palette_y)

        buf = BytesIO()
        canvas.save(buf, format="JPEG")
        return buf.getvalue()

    def _render_sacn_debug_image(self, album_image: Image.Image, rings_data: list, raw_palette: list = None) -> bytes:
        album_size = 300
        ring_area_size = 300
        info_width = 200
        padding = 20
        palette_height = 520 if raw_palette else 0
        total_width = album_size + padding + ring_area_size + padding + info_width
        total_height = max(album_size, ring_area_size) + 2 * padding + palette_height
        canvas = Image.new("RGB", (total_width, total_height), (30, 30, 30))
        draw = ImageDraw.Draw(canvas)

        # Left: album art
        resized_album = album_image.resize((album_size, album_size))
        canvas.paste(resized_album, (0, padding))

        # Track info below album
        if self._last_track_info:
            draw.text((4, padding + album_size + 4), self._last_track_info[:50], fill=(200, 200, 200))

        # Center: 3 concentric rings of colored dots
        ring_cx = album_size + padding + ring_area_size // 2
        ring_cy = padding + ring_area_size // 2
        max_radius = ring_area_size // 2 - 15
        ring_labels = ["outer", "mid", "inner"]
        ring_radii = [max_radius, max_radius * 2 // 3, max_radius // 3]
        dot_size = max(2, int(ring_radii[2] * 2 * math.pi / self._strip_length / 2.5))

        for ring_idx, (ring_pixels, ring_r) in enumerate(zip(rings_data, ring_radii)):
            for i, (r, g, b) in enumerate(ring_pixels):
                angle = (i / self._strip_length) * 2 * math.pi - math.pi / 2
                x = ring_cx + ring_r * math.cos(angle)
                y = ring_cy + ring_r * math.sin(angle)
                draw.ellipse(
                    [x - dot_size, y - dot_size, x + dot_size, y + dot_size],
                    fill=(r, g, b),
                )

        draw.text((ring_cx - 30, ring_cy - 8), "sACN mode", fill=(200, 200, 200))

        # Right: info panel
        info_x = album_size + padding + ring_area_size + padding
        y = padding

        draw.text((info_x, y), "Mode: sACN", fill=(255, 255, 255))
        y += 22
        draw.text((info_x, y), f"Pixels: {self._strip_length}", fill=(200, 200, 200))
        y += 18
        draw.text((info_x, y), f"Offset: {self._pixel_offset}", fill=(200, 200, 200))
        y += 18
        draw.text((info_x, y), "Rings: 3 concentric", fill=(200, 200, 200))
        y += 30

        # Show sample colors per ring
        for ring_idx, label in enumerate(ring_labels):
            draw.text((info_x, y), f"Ring {ring_idx} ({label}):", fill=(255, 255, 255))
            y += 18
            ring_pixels = rings_data[ring_idx]
            step = max(1, len(ring_pixels) // 6)
            for i in range(0, min(len(ring_pixels), 6 * step), step):
                color = ring_pixels[i]
                color_tuple = (color[0], color[1], color[2])
                draw.rectangle([info_x + 10, y, info_x + 24, y + 12], fill=color_tuple)
                draw.text((info_x + 30, y), f"[{i}]", fill=(180, 180, 180))
                y += 16
            y += 6

        if raw_palette:
            palette_y = max(album_size, ring_area_size) + 2 * padding
            self._draw_raw_palette(draw, raw_palette, padding, palette_y)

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
            if from_dm_from_extra(extra):
                raise NoCaptureToStoreError()
            placeholder = Image.new("RGB", (300, 100), (30, 30, 30))
            draw = ImageDraw.Draw(placeholder)
            draw.text((10, 40), "No playback yet", fill=(255, 255, 255))
            buf = BytesIO()
            placeholder.save(buf, format="JPEG")
            return ([NamedImage("spotify-viz", buf.getvalue(), CameraMimeType.JPEG)], ResponseMetadata())
        if from_dm_from_extra(extra):
            if self._last_image is self._last_captured_image:
                raise NoCaptureToStoreError()
            self._last_captured_image = self._last_image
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
