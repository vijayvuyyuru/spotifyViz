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
from viam.utils import ValueTypes, from_dm_from_extra

try:
    from models.led_commands import (
        off_command, rainbow_comet_command, find_dependency,
        FX_METEOR, FX_RAINBOW, FX_SOLID, FX_BREATHE, PAL_RAINBOW,
    )
except ModuleNotFoundError:
    from .led_commands import (
        off_command, rainbow_comet_command, find_dependency,
        FX_METEOR, FX_RAINBOW, FX_SOLID, FX_BREATHE, PAL_RAINBOW,
    )

FX_NAMES = {FX_SOLID: "Solid", FX_BREATHE: "Breathe", FX_RAINBOW: "Rainbow", FX_METEOR: "Meteor"}


class DefaultViz(Camera, EasyResource):
    MODEL: ClassVar[Model] = Model(
        ModelFamily("vijayapt", "spotify-viz"), "default-viz"
    )

    led_module: GenericComponent = None
    _last_image: bytes | None = None
    _last_captured_image: bytes | None = None

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> Self:
        resource = super().new(config, dependencies)
        module_name = config.attributes["led_module"]
        resource.led_module = find_dependency(dependencies, module_name, resource.logger)
        resource.logger.info("DefaultViz configured")
        return resource

    @classmethod
    def validate_config(cls, config: ComponentConfig) -> Tuple[Sequence[str], Sequence[str]]:
        if "led_module" not in config.attributes:
            raise ValueError("led_module must be provided")
        return ([config.attributes["led_module"]], [])

    def _render_debug_image(self, active: bool) -> bytes:
        width, height = 400, 200
        canvas = Image.new("RGB", (width, height), (30, 30, 30))
        draw = ImageDraw.Draw(canvas)

        draw.text((20, 15), "Default Viz", fill=(255, 255, 255))
        status = "ON — Rainbow Comet" if active else "OFF"
        draw.text((20, 40), f"Status: {status}", fill=(180, 255, 180) if active else (255, 150, 150))

        if active:
            y = 70
            for seg in rainbow_comet_command.get("seg", []):
                fx_name = FX_NAMES.get(seg.get("fx", -1), f"fx={seg.get('fx')}")
                sx = seg.get("sx", "?")
                ix = seg.get("ix", "?")
                pal = seg.get("pal", 0)
                pal_str = f" pal={pal}" if pal else ""
                draw.text((20, y), f"Seg {seg['id']}: {fx_name} sx={sx} ix={ix}{pal_str}", fill=(200, 200, 200))
                y += 22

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
        if command.get("command") == "on":
            await self.led_module.do_command(rainbow_comet_command)
            self._last_image = self._render_debug_image(active=True)
            return {"status": "success"}
        if command.get("command") == "off":
            await self.led_module.do_command(off_command)
            self._last_image = None
            return {"status": "success"}
        if command.get("command") == "status":
            return {"active": True, "description": "Default animation"}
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
            return ([NamedImage("default-viz", self._render_debug_image(active=False), CameraMimeType.JPEG)], ResponseMetadata())
        if from_dm_from_extra(extra):
            if self._last_image is self._last_captured_image:
                raise NoCaptureToStoreError()
            self._last_captured_image = self._last_image
        return ([NamedImage("default-viz", self._last_image, CameraMimeType.JPEG)], ResponseMetadata())

    async def get_point_cloud(self, *, extra=None, timeout=None, **kwargs):
        raise NotImplementedError("Point cloud not supported")

    async def get_properties(self, *, timeout=None, **kwargs):
        return GetPropertiesResponse()

    async def close(self):
        pass
