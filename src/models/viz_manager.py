from typing import ClassVar, Mapping, Optional, Sequence, Tuple
import asyncio
import time
from datetime import datetime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from typing_extensions import Self
from viam.proto.app.robot import ComponentConfig
from viam.proto.common import ResourceName
from viam.resource.base import ResourceBase
from viam.resource.easy_resource import EasyResource
from viam.resource.types import Model, ModelFamily
from viam.services.generic import Generic
from viam.components.generic import Generic as GenericComponent
from viam.utils import ValueTypes

try:
    from models.led_commands import off_command, find_dependency
except ModuleNotFoundError:
    from .led_commands import off_command, find_dependency


class VizManager(Generic, EasyResource):
    MODEL: ClassVar[Model] = Model(
        ModelFamily("vijayapt", "spotify-viz"), "viz-manager"
    )

    led_module: GenericComponent = None
    # {priority: [{"name": str, "service": Generic}, ...]}
    tiers: dict = {}
    current_program: str | None = None
    activated_at: float = 0.0
    rotation_interval: float = 1800.0
    quiet_hours_start: int = 1
    quiet_hours_end: int = 9

    _scheduler = None
    _poll_interval = 10.0
    _loop = None

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> Self:
        resource = super().new(config, dependencies)

        resource._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(resource._loop)

        # Config values
        resource._poll_interval = float(config.attributes["interval"]) if "interval" in config.attributes else 10.0
        resource.rotation_interval = float(config.attributes["rotation_interval"]) if "rotation_interval" in config.attributes else 1800.0
        resource.quiet_hours_start = int(config.attributes["quiet_hours_start"]) if "quiet_hours_start" in config.attributes else 1
        resource.quiet_hours_end = int(config.attributes["quiet_hours_end"]) if "quiet_hours_end" in config.attributes else 9

        # Resolve LED module (component dependency)
        module_name = config.attributes["led_module"]
        resource.led_module = find_dependency(dependencies, module_name, resource.logger)

        # Resolve visualizer programs (service dependencies) and group by priority
        resource.tiers = {}
        for prog in list(config.attributes["programs"]):
            prog_dict = dict(prog)
            name = prog_dict["name"]
            priority = int(prog_dict["priority"])
            service = find_dependency(dependencies, name, resource.logger)
            if priority not in resource.tiers:
                resource.tiers[priority] = []
            resource.tiers[priority].append({"name": name, "service": service})

        resource.current_program = None
        resource.activated_at = 0.0

        resource._start_polling()
        resource.logger.info(
            f"VizManager configured: {len(resource.tiers)} tier(s), "
            f"poll={resource._poll_interval}s, rotation={resource.rotation_interval}s"
        )
        return resource

    @classmethod
    def validate_config(cls, config: ComponentConfig) -> Tuple[Sequence[str], Sequence[str]]:
        if "led_module" not in config.attributes:
            raise ValueError("led_module must be provided")
        if "programs" not in config.attributes:
            raise ValueError("programs must be provided")

        programs = list(config.attributes["programs"])
        if len(programs) == 0:
            raise ValueError("programs must contain at least one entry")

        deps = [config.attributes["led_module"]]
        for prog in programs:
            prog_dict = dict(prog)
            if "name" not in prog_dict:
                raise ValueError("each program must have a 'name'")
            if "priority" not in prog_dict:
                raise ValueError("each program must have a 'priority'")
            deps.append(prog_dict["name"])
        return (deps, [])

    def _start_polling(self):
        if self._scheduler is None:
            self._scheduler = AsyncIOScheduler()
            self._scheduler.add_job(
                self._poll,
                trigger=IntervalTrigger(seconds=int(self._poll_interval)),
                id="viz_manager_poll",
                next_run_time=datetime.now(),
            )
            self._scheduler.start()

    def _stop_polling(self):
        if self._scheduler is not None:
            self._scheduler.remove_job("viz_manager_poll")
            self._scheduler.shutdown()
            self._scheduler = None

    def _is_quiet_hours(self) -> bool:
        hour = datetime.now().hour
        if self.quiet_hours_start < self.quiet_hours_end:
            return self.quiet_hours_start <= hour < self.quiet_hours_end
        else:
            # Wraps midnight, e.g. 23 -> 6
            return hour >= self.quiet_hours_start or hour < self.quiet_hours_end

    def _find_service(self, name: str):
        """Look up a program's service object by name across all tiers."""
        for programs in self.tiers.values():
            for prog in programs:
                if prog["name"] == name:
                    return prog["service"]
        return None

    async def _switch_to(self, new_name: str, new_service):
        """Switch active program: turn off old first, then turn on new."""
        # Turn off the old program first so sACN is torn down before new commands arrive
        if self.current_program and self.current_program != new_name:
            old_service = self._find_service(self.current_program)
            if old_service:
                try:
                    await old_service.do_command({"command": "off"})
                except Exception as e:
                    self.logger.warning(f"Error turning off {self.current_program}: {e}")
            # Send off to LED module to ensure clean state
            try:
                await self.led_module.do_command(off_command)
            except Exception as e:
                self.logger.warning(f"Error sending off to LED module: {e}")

        # Turn on the new program
        try:
            await new_service.do_command({"command": "on"})
        except Exception as e:
            self.logger.warning(f"Error turning on {new_name}: {e}")

        self.current_program = new_name
        self.activated_at = time.monotonic()
        self.logger.info(f"Switched to program: {new_name}")

    async def _poll(self):
        # 1. Check quiet hours
        if self._is_quiet_hours():
            if self.current_program:
                old_service = self._find_service(self.current_program)
                if old_service:
                    try:
                        await old_service.do_command({"command": "off"})
                    except Exception as e:
                        self.logger.warning(f"Error turning off {self.current_program} for quiet hours: {e}")
                self.current_program = None
                self.activated_at = 0.0
            # Safety net: ensure LEDs are off
            try:
                await self.led_module.do_command(off_command)
            except Exception as e:
                self.logger.warning(f"Error sending off command to LED module: {e}")
            return

        # 2. Walk priority tiers from highest to lowest
        for priority in sorted(self.tiers.keys(), reverse=True):
            programs = self.tiers[priority]

            # Query status of all programs in this tier
            active_programs = []
            for prog in programs:
                try:
                    result = await prog["service"].do_command({"command": "status"})
                    if result.get("active", False):
                        active_programs.append(prog)
                except Exception as e:
                    self.logger.warning(f"Error getting status from {prog['name']}: {e}")

            if not active_programs:
                continue

            # Found active programs in this tier
            active_names = [p["name"] for p in active_programs]

            # Is the current program in this tier's active set?
            if self.current_program in active_names:
                elapsed = time.monotonic() - self.activated_at
                if elapsed < self.rotation_interval:
                    # Keep current program
                    return

                # Rotation interval elapsed — advance round-robin
                current_idx = active_names.index(self.current_program)
                next_idx = (current_idx + 1) % len(active_programs)
                next_prog = active_programs[next_idx]
                if next_prog["name"] != self.current_program:
                    await self._switch_to(next_prog["name"], next_prog["service"])
                else:
                    # Only one active; just reset the timer
                    self.activated_at = time.monotonic()
                return

            # Current program is from a different tier (or None) — switch to first in this tier
            await self._switch_to(active_programs[0]["name"], active_programs[0]["service"])
            return

        # 3. No program reported active — fallback: LEDs off
        if self.current_program:
            old_service = self._find_service(self.current_program)
            if old_service:
                try:
                    await old_service.do_command({"command": "off"})
                except Exception as e:
                    self.logger.warning(f"Error turning off {self.current_program}: {e}")
            self.current_program = None
            self.activated_at = 0.0
        try:
            await self.led_module.do_command(off_command)
        except Exception as e:
            self.logger.warning(f"Error sending off command to LED module: {e}")

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> Mapping[str, ValueTypes]:
        cmd = command.get("command")
        if cmd == "on":
            self._start_polling()
            return {"status": "success"}
        if cmd == "off":
            self._stop_polling()
            # Turn off current program
            if self.current_program:
                svc = self._find_service(self.current_program)
                if svc:
                    try:
                        await svc.do_command({"command": "off"})
                    except Exception:
                        pass
                self.current_program = None
                self.activated_at = 0.0
            return {"status": "success"}
        if cmd == "status":
            description = "No active program"
            if self.current_program:
                svc = self._find_service(self.current_program)
                if svc:
                    try:
                        result = await svc.do_command({"command": "status"})
                        description = result.get("description", self.current_program)
                    except Exception:
                        description = self.current_program

            # Build tier summary
            tier_summary = {}
            for priority in sorted(self.tiers.keys(), reverse=True):
                programs = self.tiers[priority]
                tier_summary[str(priority)] = [p["name"] for p in programs]

            elapsed = time.monotonic() - self.activated_at if self.activated_at else 0.0

            return {
                "active_program": self.current_program,
                "description": description,
                "quiet_hours": self._is_quiet_hours(),
                "tiers": tier_summary,
                "rotation_elapsed_s": round(elapsed, 1),
                "rotation_interval_s": self.rotation_interval,
            }
        return {"error": "Unknown command"}

    async def close(self):
        self._stop_polling()
        # Turn off all programs
        for programs in self.tiers.values():
            for prog in programs:
                try:
                    await prog["service"].do_command({"command": "off"})
                except Exception:
                    pass
        self.current_program = None
        self.activated_at = 0.0
        if self._loop:
            self._loop.close()
            self._loop = None
