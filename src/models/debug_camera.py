from typing import Any, ClassVar, Dict, Mapping, Optional, Sequence, Tuple
from io import BytesIO

import colorsys
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from typing_extensions import Self
from viam.proto.app.robot import ComponentConfig
from viam.proto.common import ResourceName, ResponseMetadata
from viam.proto.component.camera import GetPropertiesResponse
from viam.resource.base import ResourceBase
from viam.resource.easy_resource import EasyResource
from viam.resource.types import Model, ModelFamily
from viam.components.camera import Camera
from viam.media.video import NamedImage, CameraMimeType

try:
    from models.led_commands import FX_BREATHE, FX_METEOR, FX_RAINBOW, FX_SOLID
except ModuleNotFoundError:
    from .led_commands import FX_BREATHE, FX_METEOR, FX_RAINBOW, FX_SOLID

# Reuse the color extraction pipeline from spotify_viz
try:
    from models.spotify_viz import SpotifyViz
except ModuleNotFoundError:
    from .spotify_viz import SpotifyViz

FX_NAMES = {
    FX_SOLID: "Solid",
    FX_BREATHE: "Breathe",
    FX_RAINBOW: "Rainbow",
    FX_METEOR: "Meteor",
}


class DebugCamera(Camera, EasyResource):
    MODEL: ClassVar[Model] = Model(
        ModelFamily("vijayapt", "spotify-viz"), "debug-camera"
    )

    album_url: str = ""

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> Self:
        resource = super().new(config, dependencies)
        resource.logger.info("DebugCamera configured")
        return resource

    @classmethod
    def validate_config(cls, config: ComponentConfig) -> Tuple[Sequence[str], Sequence[str]]:
        return ([], [])

    async def do_command(
        self,
        command: Mapping[str, Any],
        *,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Mapping[str, Any]:
        if "album_url" in command:
            self.album_url = command["album_url"]
            return {"status": "ok", "album_url": self.album_url}
        return {"error": "Unknown command. Send {\"album_url\": \"...\"}"}

    def _render(self) -> Image.Image:
        """Download album art, extract colors, and render the debug composite."""
        viz = SpotifyViz.__new__(SpotifyViz)

        # Download album art
        resp = requests.get(self.album_url)
        album_img = Image.open(BytesIO(resp.content)).convert("RGB")
        blurred = viz.blur_image(album_img)

        # Extract colors through the full pipeline
        all_colors = viz.get_dominant_colors(blurred, num_colors=10)
        top3 = all_colors[:3]
        enhanced = viz.enhance_colors(top3)

        # Pad to 3 if needed
        while len(enhanced) < 3:
            enhanced.append(enhanced[0] if enhanced else [255, 255, 255])

        # Generate the WLED command to show animation info
        led_cmd = viz.generate_do_command(enhanced)
        segments = led_cmd.get("seg", [])

        # --- Build composite image ---
        album_size = 300
        swatch_area_size = 300
        info_width = 300
        padding = 20
        total_width = album_size + padding + swatch_area_size + padding + info_width
        total_height = max(album_size, swatch_area_size) + 2 * padding
        canvas = Image.new("RGB", (total_width, total_height), (30, 30, 30))
        draw = ImageDraw.Draw(canvas)

        # Left: album art
        resized_album = album_img.resize((album_size, album_size))
        canvas.paste(resized_album, (0, padding))

        # Center: overlapping color squares (seg 0 largest, seg 2 smallest)
        cx = album_size + padding + swatch_area_size // 2
        cy = padding + swatch_area_size // 2
        sizes = [240, 160, 80]  # seg 0, seg 1, seg 2
        for i, size in enumerate(sizes):
            color = tuple(int(c) for c in enhanced[i])
            x0 = cx - size // 2
            y0 = cy - size // 2
            draw.rectangle([x0, y0, x0 + size, y0 + size], fill=color)
            # Label segment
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
            line = f"  [{seg['id']}] {fx_name} sx={sx} ix={ix}"
            draw.text((info_x, y), line, fill=(255, 255, 255))
            y += 18
            col_str = f"      col={col}"
            draw.text((info_x, y), col_str, fill=tuple(int(c) for c in col))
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

        return canvas

    async def get_images(
        self,
        *,
        filter_source_names: Optional[Sequence[str]] = None,
        extra: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Tuple[Sequence[NamedImage], ResponseMetadata]:
        if not self.album_url:
            # Return a placeholder
            img = Image.new("RGB", (300, 100), (30, 30, 30))
            draw = ImageDraw.Draw(img)
            draw.text((10, 40), "No album_url set", fill=(255, 255, 255))
            buf = BytesIO()
            img.save(buf, format="JPEG")
            return ([NamedImage("debug", buf.getvalue(), CameraMimeType.JPEG)], ResponseMetadata())

        img = self._render()
        buf = BytesIO()
        img.save(buf, format="JPEG")

        return ([NamedImage("debug", buf.getvalue(), CameraMimeType.JPEG)], ResponseMetadata())

    async def get_point_cloud(
        self,
        *,
        extra: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Tuple[bytes, str]:
        raise NotImplementedError("Point cloud not supported")

    async def get_properties(self, *, timeout: Optional[float] = None, **kwargs) -> GetPropertiesResponse:
        return GetPropertiesResponse()

    async def close(self):
        pass


def _contrast_color(rgb: tuple) -> tuple:
    """Return black or white depending on which contrasts better."""
    r, g, b = rgb
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
    return (0, 0, 0) if luminance > 0.5 else (255, 255, 255)
