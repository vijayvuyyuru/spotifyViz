from typing import ClassVar, Mapping, Optional, Sequence

from typing_extensions import Self
from viam.proto.app.robot import ComponentConfig
from viam.proto.common import ResourceName
from viam.resource.base import ResourceBase
from viam.resource.easy_resource import EasyResource
from viam.resource.types import Model, ModelFamily
from viam.services.generic import *
from viam.components.generic import Generic as GenericComponent
from viam.utils import ValueTypes

try:
    from models.led_commands import off_command, rainbow_comet_command
except ModuleNotFoundError:
    from .led_commands import off_command, rainbow_comet_command


class DefaultViz(Generic, EasyResource):
    MODEL: ClassVar[Model] = Model(
        ModelFamily("vijayapt", "spotify-viz"), "default-viz"
    )

    led_module: GenericComponent = None

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> Self:
        return super().new(config, dependencies)

    @classmethod
    def validate_config(cls, config: ComponentConfig) -> Sequence[str]:
        if "led_module" not in config.attributes:
            raise ValueError("led_module must be provided")
        return [config.attributes["led_module"]]

    def reconfigure(
        self, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ):
        module_name = config.attributes["led_module"]
        self.led_module = dependencies[GenericComponent.get_resource_name(module_name)]
        self.logger.info("DefaultViz configured")
        return super().reconfigure(config, dependencies)

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Mapping[str, ValueTypes]:
        if command.get("command") == "on":
            await self.led_module.do_command(rainbow_comet_command)
            return {"status": "success"}
        if command.get("command") == "off":
            await self.led_module.do_command(off_command)
            return {"status": "success"}
        if command.get("command") == "status":
            return {"active": True, "description": "Default animation"}
        return {"error": "Unknown command"}

    async def close(self):
        pass
