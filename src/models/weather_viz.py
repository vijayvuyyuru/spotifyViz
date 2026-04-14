from typing import Any, ClassVar, Dict, Mapping, Optional, Sequence, Tuple
import asyncio
from datetime import datetime
from io import BytesIO

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from PIL import Image, ImageDraw

from typing_extensions import Self
from viam.proto.app.robot import ComponentConfig
from viam.proto.common import ResourceName, ResponseMetadata
from viam.proto.component.camera import GetPropertiesResponse
from viam.resource.base import ResourceBase
from viam.resource.easy_resource import EasyResource
from viam.resource.types import Model, ModelFamily
from viam.components.camera import Camera
from viam.components.generic import Generic as GenericComponent
from viam.components.sensor import Sensor
from viam.errors import NoCaptureToStoreError
from viam.media.video import NamedImage, CameraMimeType
from viam.utils import ValueTypes, from_dm_from_extra

try:
    from models.led_commands import off_command, find_dependency, FX_SOLID, FX_BREATHE
except ModuleNotFoundError:
    from .led_commands import off_command, find_dependency, FX_SOLID, FX_BREATHE

FX_NAMES = {FX_SOLID: "Solid", FX_BREATHE: "Breathe"}


class WeatherViz(Camera, EasyResource):
    MODEL: ClassVar[Model] = Model(
        ModelFamily("vijayapt", "spotify-viz"), "weather-viz"
    )

    led_module: GenericComponent = None
    weather_sensor: Sensor = None
    _last_readings: dict = None
    _last_cache_key: tuple = None   # (code, is_hot) — skip update if unchanged
    _scheduler = None
    _poll_interval = 60.0
    _loop = None
    _last_image: bytes | None = None
    _last_captured_image: bytes | None = None

    # ── Color palette ─────────────────────────────────────────────────
    COLOR_SUNNY: ClassVar[list] = [255, 220, 50]
    COLOR_PRECIP: ClassVar[list] = [69, 255, 226]
    COLOR_THUNDER: ClassVar[list] = [255, 70, 0]
    COLOR_DEFAULT: ClassVar[list] = [50, 250, 10]

    COLOR_HOT_MID: ClassVar[list] = [255, 0, 120]
    COLOR_HOT_INNER: ClassVar[list] = [255, 0, 5]
    COLOR_COLD_MID: ClassVar[list] = [150, 0, 255]
    COLOR_COLD_INNER: ClassVar[list] = [0, 0, 255]

    COLOR_THUNDER_INNER: ClassVar[list] = [255, 220, 50]

    TEMP_THRESHOLD_F: ClassVar[float] = 60.0

    # ── Weather code classification ───────────────────────────────────
    SUNNY_CODES: ClassVar[frozenset] = frozenset({1000})
    CLOUDY_CODES: ClassVar[frozenset] = frozenset({
        1003, 1006, 1009, 1030, 1135, 1147,
    })
    THUNDER_CODES: ClassVar[frozenset] = frozenset({
        1087, 1273, 1276, 1279, 1282,
    })
    PRECIP_CODES: ClassVar[frozenset] = frozenset({
        1063, 1150, 1153, 1180, 1183, 1186, 1189, 1192, 1195, 1240, 1243, 1246,
        1066, 1114, 1117, 1210, 1213, 1216, 1219, 1222, 1225, 1255, 1258,
        1069, 1072, 1168, 1171, 1198, 1201, 1204, 1207, 1237, 1249, 1252, 1261, 1264,
    })

    # ── Classification ────────────────────────────────────────────────

    def _classify_weather(self, code: int) -> str:
        if code in self.SUNNY_CODES:
            return "sunny"
        if code in self.CLOUDY_CODES:
            return "cloudy"
        if code in self.THUNDER_CODES:
            return "thunder"
        if code in self.PRECIP_CODES:
            return "precipitation"
        return "default"

    def _is_hot(self, readings: dict) -> bool:
        temp = readings.get("outside_f", 70)
        return float(temp) >= self.TEMP_THRESHOLD_F

    # ── Animation generation ──────────────────────────────────────────

    def _generate_animation(self, readings: dict) -> dict:
        code = int(readings.get("code", 0))
        category = self._classify_weather(code)
        hot = self._is_hot(readings)

        if category == "thunder":
            outer = self.COLOR_THUNDER
            mid = self.COLOR_COLD_MID
            inner = self.COLOR_THUNDER_INNER
        elif category == "default":
            outer = self.COLOR_DEFAULT
            mid = self.COLOR_HOT_MID
            inner = self.COLOR_HOT_INNER
        else:
            outer_map = {
                "sunny": self.COLOR_SUNNY,
                "precipitation": self.COLOR_PRECIP,
            }
            mid = self.COLOR_HOT_MID if hot else self.COLOR_COLD_MID
            inner = self.COLOR_HOT_INNER if hot else self.COLOR_COLD_INNER

            if category == "cloudy":
                return {"on": True, "seg": [
                    {"id": 0, "fx": FX_SOLID, "col": [[0, 0, 0]]},
                    {"id": 1, "fx": FX_BREATHE, "col": [mid], "sx": 116, "ix": 255},
                    {"id": 2, "fx": FX_BREATHE, "col": [inner], "sx": 164, "ix": 255},
                ]}

            outer = outer_map[category]

        return {"on": True, "seg": [
            {"id": 0, "fx": FX_BREATHE, "col": [outer], "sx": 140, "ix": 255},
            {"id": 1, "fx": FX_BREATHE, "col": [mid], "sx": 116, "ix": 255},
            {"id": 2, "fx": FX_BREATHE, "col": [inner], "sx": 164, "ix": 255},
        ]}

    # ── Debug image ──────────────────────────────────────────────────

    def _render_debug_image(self, readings: dict, led_command: dict) -> bytes:
        width, height = 500, 300
        canvas = Image.new("RGB", (width, height), (30, 30, 30))
        draw = ImageDraw.Draw(canvas)

        code = int(readings.get("code", 0))
        category = self._classify_weather(code)
        hot = self._is_hot(readings)
        condition = readings.get("condition", "Unknown")
        temp = readings.get("outside_f", "?")

        # Header
        y = 15
        draw.text((20, y), "Weather Viz", fill=(255, 255, 255))
        y += 25
        draw.text((20, y), f"{condition} (code {code})", fill=(200, 200, 200))
        y += 20
        draw.text((20, y), f"Category: {category}  |  Temp: {temp}F ({'hot' if hot else 'cold'})", fill=(200, 200, 200))
        y += 30

        # Color swatches for the 3 rings
        segments = led_command.get("seg", [])
        ring_labels = ["Outer (weather)", "Mid (temp)", "Inner (temp)"]
        for i, seg in enumerate(segments):
            col = seg.get("col", [[0, 0, 0]])[0]
            color_tuple = tuple(int(c) for c in col)
            fx_name = FX_NAMES.get(seg.get("fx", -1), f"fx={seg.get('fx')}")
            sx = seg.get("sx", "?")
            ix = seg.get("ix", "?")

            draw.rectangle([20, y, 50, y + 30], fill=color_tuple)
            label = ring_labels[i] if i < len(ring_labels) else f"Ring {i}"
            draw.text((60, y + 2), f"Seg {i} — {label}", fill=(255, 255, 255))
            draw.text((60, y + 16), f"{fx_name} sx={sx} ix={ix} col={list(col)}", fill=(180, 180, 180))
            y += 40

        # Raw readings
        y += 10
        draw.text((20, y), "Readings:", fill=(255, 255, 255))
        y += 18
        for key in ["outside_f", "humidity", "code", "condition"]:
            if key in readings:
                draw.text((30, y), f"{key}: {readings[key]}", fill=(180, 180, 180))
                y += 16

        buf = BytesIO()
        canvas.save(buf, format="JPEG")
        return buf.getvalue()

    # ── Scheduler ─────────────────────────────────────────────────────

    def _start_visualization(self):
        if self._scheduler is None:
            self._scheduler = AsyncIOScheduler()
            self._scheduler.add_job(
                self._update_weather,
                trigger=IntervalTrigger(seconds=int(self._poll_interval)),
                id="weather_viz_job",
                next_run_time=datetime.now(),
            )
            self._scheduler.start()
            self._last_cache_key = None
            self.logger.info(
                f"Started weather scheduler with interval {int(self._poll_interval)}s"
            )

    def _stop_visualization(self):
        if self._scheduler is not None:
            self._scheduler.remove_job("weather_viz_job")
            self._scheduler.shutdown()
            self._scheduler = None
            self._last_cache_key = None
            self.logger.info("Stopped weather scheduler")

    # ── Poll method ───────────────────────────────────────────────────

    async def _update_weather(self):
        try:
            readings = await self.weather_sensor.get_readings()
            self._last_readings = readings

            code = int(readings.get("code", 0))
            hot = self._is_hot(readings)
            cache_key = (code, hot)

            if cache_key == self._last_cache_key:
                return

            led_command = self._generate_animation(readings)
            self._last_image = self._render_debug_image(readings, led_command)
            await self.led_module.do_command(led_command)

            self._last_cache_key = cache_key
            condition = readings.get("condition", "Unknown")
            category = self._classify_weather(code)
            self.logger.info(
                f"Weather updated: {condition} (code {code}, {category}/{'hot' if hot else 'cold'})"
            )
        except Exception as e:
            self.logger.error(f"Error updating weather: {e}")

    # ── Lifecycle ─────────────────────────────────────────────────────

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> Self:
        resource = super().new(config, dependencies)

        resource._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(resource._loop)

        resource._poll_interval = float(config.attributes["interval"])

        module_name = config.attributes["led_module"]
        resource.led_module = find_dependency(dependencies, module_name, resource.logger)

        sensor_name = config.attributes["weather_sensor"]
        resource.weather_sensor = find_dependency(dependencies, sensor_name, resource.logger)

        resource._last_readings = None
        resource._last_cache_key = None

        resource.logger.info("WeatherViz configured")
        return resource

    @classmethod
    def validate_config(cls, config: ComponentConfig) -> Tuple[Sequence[str], Sequence[str]]:
        if "interval" in config.attributes:
            try:
                val = float(config.attributes["interval"])
                if val <= 0:
                    raise ValueError("interval must be greater than 0")
            except (ValueError, TypeError):
                raise ValueError("interval must be a positive number")
        else:
            raise ValueError("interval must be provided")

        if "led_module" not in config.attributes:
            raise ValueError("led_module must be provided")
        if "weather_sensor" not in config.attributes:
            raise ValueError("weather_sensor must be provided")

        return ([config.attributes["led_module"], config.attributes["weather_sensor"]], [])

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Mapping[str, ValueTypes]:
        cmd = command.get("command")
        if cmd == "off":
            self._stop_visualization()
            self._last_image = None
            return {"status": "success"}
        if cmd == "on":
            self._stop_visualization()
            self._start_visualization()
            return {"status": "success"}
        if cmd == "status":
            return self._get_status()
        return {"error": "Unknown command"}

    def _get_status(self) -> Mapping[str, ValueTypes]:
        if self._last_readings:
            condition = self._last_readings.get("condition", "Unknown")
            temp = self._last_readings.get("outside_f", "?")
            return {"active": True, "description": f"{condition}, {temp}F"}
        return {"active": True, "description": "Waiting for first reading"}

    # ── Camera methods ────────────────────────────────────────────────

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
            draw.text((10, 40), "Waiting for weather data", fill=(255, 255, 255))
            buf = BytesIO()
            placeholder.save(buf, format="JPEG")
            return ([NamedImage("weather-viz", buf.getvalue(), CameraMimeType.JPEG)], ResponseMetadata())
        if from_dm_from_extra(extra):
            if self._last_image is self._last_captured_image:
                raise NoCaptureToStoreError()
            self._last_captured_image = self._last_image
        return ([NamedImage("weather-viz", self._last_image, CameraMimeType.JPEG)], ResponseMetadata())

    async def get_point_cloud(self, *, extra=None, timeout=None, **kwargs):
        raise NotImplementedError("Point cloud not supported")

    async def get_properties(self, *, timeout=None, **kwargs):
        return GetPropertiesResponse()

    async def close(self):
        self._stop_visualization()
        self.led_module = None
        self.weather_sensor = None
        self._last_readings = None
        self._last_cache_key = None
        if self._loop:
            self._loop.close()
            self._loop = None
