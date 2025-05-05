from typing import ClassVar, Final, Mapping, Optional, Sequence
import threading
import time

from typing_extensions import Self
from viam.proto.app.robot import ComponentConfig
from viam.proto.common import ResourceName
from viam.resource.base import ResourceBase
from viam.resource.easy_resource import EasyResource
from viam.resource.types import Model, ModelFamily
from viam.services.generic import *
from viam.utils import ValueTypes


class SpotifyViz(Generic, EasyResource):
    # To enable debug-level logging, either run viam-server with the --debug option,
    # or configure your resource/machine to display debug logs.
    MODEL: ClassVar[Model] = Model(
        ModelFamily("vijayapt", "spotify-viz"), "spotify-viz"
    )
    
    # Default visualization interval in seconds
    DEFAULT_VISUALIZATION_INTERVAL: ClassVar[float] = 5.0
    
    def __init__(self):
        super().__init__()
        self._visualization_thread = None
        self._stop_event = threading.Event()
        self._visualization_interval = self.DEFAULT_VISUALIZATION_INTERVAL

    def visualize(self):
        """Method to be called periodically for visualization.
        Override this method in your implementation.
        """
        self.logger.info("Visualization method called")
        # Add your visualization logic here

    def _visualization_loop(self):
        """Background thread that runs the visualization at regular intervals."""
        while not self._stop_event.is_set():
            try:
                self.visualize()
            except Exception as e:
                self.logger.error(f"Error in visualization loop: {e}")
            time.sleep(self._visualization_interval)

    def _start_visualization_thread(self):
        """Start the visualization thread if it's not already running."""
        if self._visualization_thread is None or not self._visualization_thread.is_alive():
            self._stop_event.clear()
            self._visualization_thread = threading.Thread(
                target=self._visualization_loop,
                daemon=True
            )
            self._visualization_thread.start()
            self.logger.info(f"Started visualization thread with interval {self._visualization_interval}s")

    def _stop_visualization_thread(self):
        """Stop the visualization thread if it's running."""
        if self._visualization_thread and self._visualization_thread.is_alive():
            self._stop_event.set()
            self._visualization_thread.join(timeout=2.0)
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
                int(config.attributes["interval"])
            except (ValueError, TypeError):
                raise ValueError("interval must be an integer")
        if ""
        return []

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
        
        # Update visualization interval from config if provided
        if config.attributes and "visualization_interval" in config.attributes:
            try:
                self._visualization_interval = float(config.attributes["visualization_interval"])
            except (ValueError, TypeError) as e:
                self.logger.warning(f"Invalid visualization_interval in config, using default: {e}")
                self._visualization_interval = self.DEFAULT_VISUALIZATION_INTERVAL
        
        # Start new visualization thread
        self._start_visualization_thread()
        
        return super().reconfigure(config, dependencies)

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: Optional[float] = None,
        **kwargs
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

