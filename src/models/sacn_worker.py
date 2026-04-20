"""sACN worker process — owns the sacn library, animators, and UDP socket.

Runs in a separate process with its own GIL to avoid viam-server GIL contention.
Receives commands from the parent process via a pipe.

Commands (sent as dicts):
  {"cmd": "send_rings", "data": [ring0, ring1, ring2]}  — ring = list of (r,g,b) tuples
  {"cmd": "send_solid", "colors": [[r,g,b], ...], "strip_length": 144}
  {"cmd": "start_rotation", "rings": [...], "fps": 30, "reverse": bool, "offset": int}
  {"cmd": "start_color_cycle", "colors": [...], "steps": 40, "time": 1.0, "strip_length": 144}
  {"cmd": "update_rings", "data": [...]}
  {"cmd": "update_colors", "colors": [...]}
  {"cmd": "stop_animator"}
  {"cmd": "yield_to_http"}  — deactivate outputs so WLED accepts HTTP
  {"cmd": "shutdown"}
"""

import sacn
import threading
import time


def _lerp_color(c1, c2, t):
    return [int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3)]


class WorkerAnimator:
    """Base for animators running inside the worker process. Direct sacn writes, no GIL contention."""

    def __init__(self, sender, num_universes):
        self._sender = sender
        self._num_universes = num_universes
        self._stop_event = threading.Event()
        self._thread = None

    def _send_rings(self, ring_data):
        for i, ring in enumerate(ring_data):
            dmx = tuple(v for r, g, b in ring for v in (r, g, b))
            self._sender[i + 1].dmx_data = dmx

    def _send_solid(self, colors, strip_length):
        for i, color in enumerate(colors):
            dmx = tuple(color * strip_length)
            self._sender[i + 1].dmx_data = dmx

    def start(self):
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _run(self):
        raise NotImplementedError


class RotationWorkerAnimator(WorkerAnimator):
    def __init__(self, sender, num_universes, rings_data, fps, reverse, offset):
        super().__init__(sender, num_universes)
        self._rings = [list(ring) for ring in rings_data]
        self._fps = fps
        self._reverse = reverse
        self._offset = offset

    def update_rings(self, rings_data):
        for i in range(len(self._rings)):
            self._rings[i] = list(rings_data[i])

    def _run(self):
        interval = 1.0 / self._fps
        while not self._stop_event.is_set():
            for ring in self._rings:
                if self._reverse:
                    ring.insert(0, ring.pop())
                else:
                    ring.append(ring.pop(0))

            ring_data = []
            for ring in self._rings:
                data = list(ring)
                offset = self._offset % len(data)
                data = data[offset:] + data[:offset]
                ring_data.append(data)

            self._send_rings(ring_data)
            self._stop_event.wait(interval)


class ColorCycleWorkerAnimator(WorkerAnimator):
    def __init__(self, sender, num_universes, colors, steps, transition_time, strip_length):
        super().__init__(sender, num_universes)
        self._colors = list(colors)
        self._steps = steps
        self._transition_time = transition_time
        self._strip_length = strip_length

    def update_colors(self, colors):
        self._colors = list(colors)

    def _run(self):
        sleep_time = self._transition_time / self._steps
        offset = 0
        num_colors = len(self._colors)

        while not self._stop_event.is_set():
            for step in range(self._steps):
                if self._stop_event.is_set():
                    return
                t = step / self._steps
                colors = []
                for ring in range(3):
                    idx = (offset + ring) % num_colors
                    next_idx = (idx + 1) % num_colors
                    colors.append(_lerp_color(self._colors[idx], self._colors[next_idx], t))
                self._send_solid(colors, self._strip_length)
                self._stop_event.wait(sleep_time)
            offset = (offset + 1) % num_colors


def worker_main(pipe, wled_ip, fps):
    """Entry point for the worker process."""
    sender = sacn.sACNsender(source_name="spotify-viz-worker", fps=fps * 2)
    sender.start()

    num_universes = 3
    outputs_active = False
    animator = None

    def activate():
        nonlocal outputs_active
        if not outputs_active:
            for u in range(1, num_universes + 1):
                sender.activate_output(u)
                sender[u].destination = wled_ip
            outputs_active = True

    def deactivate():
        nonlocal outputs_active
        if outputs_active:
            for u in range(1, num_universes + 1):
                sender.deactivate_output(u)
            outputs_active = False

    def stop_animator():
        nonlocal animator
        if animator:
            animator.stop()
            animator = None

    try:
        while True:
            if not pipe.poll(0.1):
                continue

            msg = pipe.recv()
            cmd = msg.get("cmd")

            if cmd == "send_rings":
                activate()
                data = msg["data"]
                for i, ring in enumerate(data):
                    dmx = tuple(v for r, g, b in ring for v in (r, g, b))
                    sender[i + 1].dmx_data = dmx

            elif cmd == "send_solid":
                activate()
                colors = msg["colors"]
                strip_length = msg["strip_length"]
                for i, color in enumerate(colors):
                    dmx = tuple(color * strip_length)
                    sender[i + 1].dmx_data = dmx

            elif cmd == "start_rotation":
                stop_animator()
                activate()
                animator = RotationWorkerAnimator(
                    sender, num_universes,
                    rings_data=msg["rings"],
                    fps=msg["fps"],
                    reverse=msg["reverse"],
                    offset=msg["offset"],
                )
                animator.start()

            elif cmd == "start_color_cycle":
                stop_animator()
                activate()
                animator = ColorCycleWorkerAnimator(
                    sender, num_universes,
                    colors=msg["colors"],
                    steps=msg["steps"],
                    transition_time=msg["time"],
                    strip_length=msg["strip_length"],
                )
                animator.start()

            elif cmd == "update_rings":
                if animator and isinstance(animator, RotationWorkerAnimator):
                    animator.update_rings(msg["data"])

            elif cmd == "update_colors":
                if animator and isinstance(animator, ColorCycleWorkerAnimator):
                    animator.update_colors(msg["colors"])

            elif cmd == "stop_animator":
                stop_animator()

            elif cmd == "yield_to_http":
                stop_animator()
                deactivate()

            elif cmd == "shutdown":
                stop_animator()
                deactivate()
                break

    except (EOFError, BrokenPipeError):
        pass
    finally:
        stop_animator()
        deactivate()
        sender.stop()
