"""Static calibration pattern for LED strip offset alignment.

Sends a fixed sACN frame with a distinctive pattern:
- LED 0: bright white (marks the start)
- LEDs 1-5: red (start marker tail)
- LEDs 6-35: green (first quarter)
- LEDs 36-71: blue (second quarter)
- LEDs 72-107: yellow (third quarter)
- LEDs 108-143: magenta (fourth quarter)

All 3 rings get the same pattern. Use this to visually identify
where LED 0 is on the physical strip and calibrate pixel_offset.
"""

from typing import Any, ClassVar, Dict, Mapping, Optional, Sequence, Tuple
from io import BytesIO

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
from viam.errors import NoCaptureToStoreError
from viam.media.video import NamedImage, CameraMimeType
from viam.utils import from_dm_from_extra
from viam.utils import ValueTypes

try:
    from models.led_commands import find_dependency
except ModuleNotFoundError:
    from .led_commands import find_dependency

import math


# The calibration pattern
def _build_pattern(strip_length: int) -> list:
    pattern = []
    q = strip_length // 4
    for i in range(strip_length):
        if i == 0:
            pattern.append((255, 255, 255))  # white start marker
        elif i <= 5:
            pattern.append((255, 0, 0))      # red tail
        elif i < q:
            pattern.append((0, 255, 0))      # Q1 green
        elif i < 2 * q:
            pattern.append((0, 0, 255))      # Q2 blue
        elif i < 3 * q:
            pattern.append((255, 255, 0))    # Q3 yellow
        else:
            pattern.append((255, 0, 255))    # Q4 magenta
    return pattern


class CalibrationViz(Camera, EasyResource):
    MODEL: ClassVar[Model] = Model(
        ModelFamily("vijayapt", "spotify-viz"), "calibration-viz"
    )

    led_module: GenericComponent = None
    _strip_length: int = 144
    _pixel_offset: int = 0
    _reverse_strip: bool = False
    _last_image: bytes | None = None
    _last_captured_image: bytes | None = None
    _active: bool = False

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> Self:
        resource = super().new(config, dependencies)
        module_name = config.attributes["led_module"]
        resource.led_module = find_dependency(dependencies, module_name, resource.logger)
        resource._strip_length = int(config.attributes["strip_length"]) if "strip_length" in config.attributes else 144
        resource._pixel_offset = int(config.attributes["pixel_offset"]) if "pixel_offset" in config.attributes else 0
        resource._reverse_strip = bool(config.attributes["reverse_strip"]) if "reverse_strip" in config.attributes else False
        resource._last_image = resource._render_debug_image(active=False)
        resource.logger.info("CalibrationViz configured")
        return resource

    @classmethod
    def validate_config(cls, config: ComponentConfig) -> Tuple[Sequence[str], Sequence[str]]:
        if "led_module" not in config.attributes:
            raise ValueError("led_module must be provided")
        return ([config.attributes["led_module"]], [])

    def _render_debug_image(self, active: bool) -> bytes:
        pattern = _build_pattern(self._strip_length)
        size = 400
        canvas = Image.new("RGB", (size, size), (30, 30, 30))
        draw = ImageDraw.Draw(canvas)

        cx, cy = size // 2, size // 2
        radius = size // 2 - 30
        dot_size = max(3, int(radius * 2 * math.pi / self._strip_length / 2.5))

        for i, (r, g, b) in enumerate(pattern):
            angle = (i / self._strip_length) * 2 * math.pi - math.pi / 2
            x = cx + radius * math.cos(angle)
            y = cy + radius * math.sin(angle)
            draw.ellipse(
                [x - dot_size, y - dot_size, x + dot_size, y + dot_size],
                fill=(r, g, b),
            )

        status = "ON" if active else "OFF"
        draw.text((cx - 50, cy - 30), "Calibration", fill=(255, 255, 255))
        draw.text((cx - 30, cy - 12), status, fill=(180, 255, 180) if active else (255, 150, 150))
        draw.text((cx - 60, cy + 6), "LED 0 = white dot", fill=(200, 200, 200))
        draw.text((cx - 55, cy + 22), f"offset: {self._pixel_offset}", fill=(200, 200, 200))

        buf = BytesIO()
        canvas.save(buf, format="JPEG")
        return buf.getvalue()

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Mapping[str, ValueTypes]:
        cmd = command.get("command")
        if cmd == "on":
            # Accept optional offset: {"command": "on", "offset": 10}
            if "offset" in command:
                self._pixel_offset = int(command["offset"])

            # Accept optional reverse: {"command": "on", "reverse": true}
            if "reverse" in command:
                self._reverse_strip = bool(command["reverse"])

            pattern = _build_pattern(self._strip_length)
            if self._reverse_strip:
                pattern = list(reversed(pattern))
            offset = self._pixel_offset % self._strip_length
            pattern = pattern[offset:] + pattern[:offset]

            flat = []
            for r, g, b in pattern:
                flat.extend([r, g, b])
            frame = {"command": "frame", "rings": {"0": flat, "1": flat, "2": flat}}
            await self.led_module.do_command(frame)
            self._active = True
            self._last_image = self._render_debug_image(active=True)
            return {"status": "success", "offset": self._pixel_offset}
        if cmd == "off":
            await self.led_module.do_command({"command": "off"})
            self._active = False
            self._last_image = self._render_debug_image(active=False)
            return {"status": "success"}
        if cmd == "status":
            return {"active": False, "description": "Calibration pattern", "offset": self._pixel_offset}
        return {"error": "Unknown command"}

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
            return ([NamedImage("calibration", self._render_debug_image(active=False), CameraMimeType.JPEG)], ResponseMetadata())
        if from_dm_from_extra(extra):
            if self._last_image is self._last_captured_image:
                raise NoCaptureToStoreError()
            self._last_captured_image = self._last_image
        return ([NamedImage("calibration", self._last_image, CameraMimeType.JPEG)], ResponseMetadata())

    async def get_point_cloud(self, *, extra=None, timeout=None, **kwargs):
        raise NotImplementedError("Point cloud not supported")

    async def get_properties(self, *, timeout=None, **kwargs):
        return GetPropertiesResponse()

    async def close(self):
        pass
