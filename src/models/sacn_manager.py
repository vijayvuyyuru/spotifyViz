"""Shared sACN sender singleton — parent-side API.

All visualizers in the same Python process share this singleton. Commands are
sent to a worker process via a pipe. The worker owns the sacn library and
animators, running with its own GIL to avoid viam-server contention.

Outputs stay activated between sends — release() only stops animators,
leaving the last frame displayed. yield_to_http() deactivates outputs
so WLED falls back to HTTP effects.
"""

import multiprocessing
import threading


_instance = None
_lock = threading.Lock()


class SharedSACNSender:
    def __init__(self, wled_ip: str, fps: int = 60):
        self._wled_ip = wled_ip
        self._fps = fps
        self._parent_conn, child_conn = multiprocessing.Pipe()
        self._process = multiprocessing.Process(
            target=self._start_worker,
            args=(child_conn, wled_ip, fps),
            daemon=True,
        )
        self._process.start()
        self._send_lock = threading.Lock()

    @staticmethod
    def _start_worker(pipe, wled_ip, fps):
        from models.sacn_worker import worker_main
        worker_main(pipe, wled_ip, fps)

    def _send(self, msg: dict):
        with self._send_lock:
            try:
                self._parent_conn.send(msg)
            except (BrokenPipeError, OSError):
                pass

    def claim(self):
        """No-op — the worker is always ready. Outputs activate on first send."""
        pass

    def release(self):
        """Stop any running animator. Leaves last frame on LEDs."""
        self._send({"cmd": "stop_animator"})

    def send_rings(self, ring_data: list):
        """Send 3 rings of pixel data. ring_data = list of 3 lists of (R,G,B) tuples."""
        self._send({"cmd": "send_rings", "data": ring_data})

    def send_solid_rings(self, colors: list, strip_length: int = 144):
        """Send a solid color per ring."""
        self._send({"cmd": "send_solid", "colors": colors, "strip_length": strip_length})

    def start_rotation(self, rings_data: list, fps: float, reverse: bool, pixel_offset: int):
        """Start rotation animation in the worker process."""
        self._send({
            "cmd": "start_rotation",
            "rings": rings_data,
            "fps": fps,
            "reverse": reverse,
            "offset": pixel_offset,
        })

    def start_color_cycle(self, colors: list, steps: int, transition_time: float, strip_length: int):
        """Start color cycle animation in the worker process."""
        self._send({
            "cmd": "start_color_cycle",
            "colors": colors,
            "steps": steps,
            "time": transition_time,
            "strip_length": strip_length,
        })

    def update_rings(self, rings_data: list):
        """Update rotation ring data without restarting."""
        self._send({"cmd": "update_rings", "data": rings_data})

    def update_colors(self, colors: list):
        """Update color cycle colors without restarting."""
        self._send({"cmd": "update_colors", "colors": colors})

    def yield_to_http(self):
        """Deactivate sACN outputs so WLED accepts HTTP effects."""
        self._send({"cmd": "yield_to_http"})

    def stop(self):
        """Shut down the worker process completely."""
        self._send({"cmd": "shutdown"})
        self._process.join(timeout=3.0)
        if self._process.is_alive():
            self._process.terminate()

    @property
    def is_active(self):
        return self._process.is_alive()


def get_sender(wled_ip: str, fps: int = 60) -> SharedSACNSender:
    """Get or create the shared sACN sender singleton."""
    global _instance
    with _lock:
        if _instance is None:
            _instance = SharedSACNSender(wled_ip, fps)
        return _instance


def stop_sender():
    """Stop the singleton sender. Called on module shutdown."""
    global _instance
    with _lock:
        if _instance is not None:
            _instance.stop()
            _instance = None
