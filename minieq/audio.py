"""PulseAudio / PipeWire routing: null sink -> capture -> DSP -> playback sink.

The audio pump talks to the sound server directly through ``libpulse-simple``
(ctypes) with small, explicitly bounded stream buffers.  Keeping the
server-side buffers small and avoiding intermediate pipes caps any backlog: if
processing stalls briefly, stale audio is dropped instead of piling up into a
permanent delay.
"""

import ctypes
import ctypes.util
import os
import shutil
import subprocess
import threading

from .config import (
    RATE, CHANNELS, BLOCK, LATENCY_MS, SINK_NAME, APP_NAME,
    STREAM_MAXLENGTH, STREAM_TLENGTH, STREAM_PREBUF,
    STREAM_MINREQ, STREAM_FRAGSIZE,
)


class AudioError(RuntimeError):
    pass


# ---- libpulse-simple bindings ------------------------------------------
_PA_SAMPLE_FLOAT32LE = 5
_PA_STREAM_PLAYBACK = 1
_PA_STREAM_RECORD = 2


class _PaSampleSpec(ctypes.Structure):
    _fields_ = [
        ("format", ctypes.c_int),
        ("rate", ctypes.c_uint32),
        ("channels", ctypes.c_uint8),
    ]


class _PaBufferAttr(ctypes.Structure):
    _fields_ = [
        ("maxlength", ctypes.c_uint32),
        ("tlength", ctypes.c_uint32),
        ("prebuf", ctypes.c_uint32),
        ("minreq", ctypes.c_uint32),
        ("fragsize", ctypes.c_uint32),
    ]


_PULSE_LIB = None
_PULSE_LOAD_TRIED = False


def _load_pulse_simple():
    """Load and bind libpulse-simple once; return None if unavailable."""
    global _PULSE_LIB, _PULSE_LOAD_TRIED
    if _PULSE_LOAD_TRIED:
        return _PULSE_LIB
    _PULSE_LOAD_TRIED = True
    for name in ("libpulse-simple.so.0",
                 ctypes.util.find_library("pulse-simple")):
        if not name:
            continue
        try:
            lib = ctypes.CDLL(name)
        except OSError:
            continue
        lib.pa_simple_new.argtypes = [
            ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int,
            ctypes.c_char_p, ctypes.c_char_p,
            ctypes.POINTER(_PaSampleSpec), ctypes.c_void_p,
            ctypes.POINTER(_PaBufferAttr), ctypes.POINTER(ctypes.c_int),
        ]
        lib.pa_simple_new.restype = ctypes.c_void_p
        for fn_name in ("pa_simple_read", "pa_simple_write"):
            fn = getattr(lib, fn_name)
            fn.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_int),
            ]
            fn.restype = ctypes.c_int
        lib.pa_simple_free.argtypes = [ctypes.c_void_p]
        lib.pa_simple_free.restype = None
        _PULSE_LIB = lib
        return lib
    return None


def _open_pulse_streams(lib, rec_device, play_device, prefix=APP_NAME):
    """Open directly-connected record and playback streams.

    All buffers are kept small on the server side (and there are no pipes):
      * capture  maxlength 8192 B (~21 ms), fragsize 2048 B (one 5.3 ms quantum)
      * playback maxlength 8192 B (~21 ms), tlength requested 4096 B,
        prebuf 1024 B (>0 so PipeWire-Pulse restarts playback after an
        underrun), minreq 2048 B.
    """
    spec = _PaSampleSpec(_PA_SAMPLE_FLOAT32LE, RATE, CHANNELS)
    rec_attr = _PaBufferAttr(STREAM_MAXLENGTH, 0, 0, 0, STREAM_FRAGSIZE)
    play_attr = _PaBufferAttr(STREAM_MAXLENGTH, STREAM_TLENGTH,
                              STREAM_PREBUF, STREAM_MINREQ, 0)

    def open_one(name, direction, device, attr):
        err = ctypes.c_int(0)
        handle = lib.pa_simple_new(
            None, name.encode(), direction, device.encode(), name.encode(),
            ctypes.byref(spec), None, ctypes.byref(attr), ctypes.byref(err),
        )
        if not handle:
            raise AudioError(
                f"Could not connect audio stream {name} to the sound server (error {err.value})."
            )
        return handle

    rec = open_one(f"{prefix}-in", _PA_STREAM_RECORD,
                   rec_device, rec_attr)
    try:
        play = open_one(f"{prefix}-out", _PA_STREAM_PLAYBACK,
                        play_device, play_attr)
    except Exception:
        lib.pa_simple_free(rec)
        raise
    return rec, play


def pactl(*args):
    return subprocess.run(["pactl", *args], capture_output=True, text=True)


def have_tools():
    missing = []
    if shutil.which("pactl") is None:
        missing.append("pactl")
    if _load_pulse_simple() is None:
        # Fallback path needs the command line tools.
        for tool in ("parec", "pacat"):
            if shutil.which(tool) is None:
                missing.append(tool)
    return missing


def list_sinks():
    out = pactl("list", "short", "sinks").stdout
    names = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            names.append(parts[1])
    return names


def default_sink():
    return pactl("get-default-sink").stdout.strip()


def cleanup_stale():
    """Unload null sinks left behind by a previous crashed run."""
    out = pactl("list", "short", "modules").stdout
    for line in out.splitlines():
        if "module-null-sink" in line and f"sink_name={SINK_NAME}" in line:
            mid = line.split()[0]
            if mid.isdigit():
                pactl("unload-module", mid)


class AudioGraph:
    def __init__(self, sink=None):
        self.forced = sink
        self.output_sink = None
        self.module_id = None
        self._rec = None
        self._play = None
        self._lib = None
        self._mode = None
        self.alive = False
        self.error = None
        self._stopped = False
        self._pump_stop = threading.Event()
        self._pump_started = threading.Event()
        self._pump_done = threading.Event()
        self._pump_done.set()

    # ------------------------------------------------------------------
    def start(self):
        missing = have_tools()
        if missing:
            raise AudioError("PulseAudio tools not found: " + ", ".join(missing))

        cleanup_stale()

        self.output_sink = self.forced or default_sink()
        if not self.output_sink or self.output_sink == SINK_NAME:
            self.output_sink = None
            for name in list_sinks():
                if name != SINK_NAME:
                    self.output_sink = name
                    break
        if not self.output_sink:
            raise AudioError("No valid audio output sink found.")
        if self.forced and self.forced not in list_sinks():
            raise AudioError(f"Sink not found: {self.forced}")

        r = pactl(
            "load-module", "module-null-sink",
            f"sink_name={SINK_NAME}",
            f"sink_properties=device.description={SINK_NAME}",
            f"rate={RATE}", f"channels={CHANNELS}", "format=float32le",
        )
        if r.returncode != 0:
            raise AudioError("load-module failed: " + r.stderr.strip())
        self.module_id = r.stdout.strip()

        pactl("set-sink-volume", SINK_NAME, "65536")
        pactl("set-sink-mute", SINK_NAME, "0")
        pactl("set-default-sink", SINK_NAME)
        self.route()

        self._stopped = False
        self._pump_stop.clear()
        self._pump_started.clear()
        self._pump_done.set()

        try:
            lib = _load_pulse_simple()
            if lib is not None:
                rec, play = _open_pulse_streams(
                    lib, f"{SINK_NAME}.monitor", self.output_sink)
                self._lib = lib
                self._rec, self._play = rec, play
                self._mode = "pulse"
            else:
                self._start_subprocess_fallback()
        except Exception as exc:
            self.stop()
            if isinstance(exc, AudioError):
                raise
            raise AudioError(f"Could not start audio stream: {exc}") from exc

        self.alive = True
        self.error = None

    # ------------------------------------------------------------------
    def _start_subprocess_fallback(self):
        """Fallback for systems without libpulse-simple.

        Uses parec/pacat with 5 ms requests and shrinks the kernel pipes to
        one page (~10 ms) so a stall cannot build a hundred-ms backlog.
        """
        self._mode = "proc"
        self._rec = subprocess.Popen(
            ["parec", "--raw", "--format=float32le",
             f"--rate={RATE}", f"--channels={CHANNELS}",
             f"--device={SINK_NAME}.monitor",
             f"--latency-msec={LATENCY_MS}",
             f"--process-time-msec={LATENCY_MS}",
             f"--client-name={APP_NAME}-in"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        self._play = subprocess.Popen(
            ["pacat", "--playback", "--raw", "--format=float32le",
             f"--rate={RATE}", f"--channels={CHANNELS}",
             f"--device={self.output_sink}",
             f"--latency-msec={LATENCY_MS}",
             f"--process-time-msec={LATENCY_MS}",
             "--volume=65536", f"--client-name={APP_NAME}-out"],
            stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        self._shrink_pipe(self._rec.stdout.fileno())
        self._shrink_pipe(self._play.stdin.fileno())

    @staticmethod
    def _shrink_pipe(fd):
        try:
            import fcntl
            fcntl.fcntl(fd, 1031, 4096)      # F_SETPIPE_SZ
        except Exception:                     # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    def _own_sink_input_indices(self, detailed):
        """Indices of MiniEQ's own playback stream in `pactl list sink-inputs`."""
        own = set()
        own_pid = str(os.getpid())
        for block in detailed.split("Sink Input #")[1:]:
            head = block.splitlines()[0].strip()
            idx = head.split()[0] if head else ""
            if not idx.isdigit():
                continue
            if (f'application.name = "{APP_NAME}-out"' in block
                    or f"application.process.id = \"{own_pid}\"" in block):
                own.add(idx)
        return own

    def _sink_input_indices_to_move(self, to_sink):
        detailed = pactl("list", "sink-inputs").stdout
        own = self._own_sink_input_indices(detailed)
        result = []
        for block in detailed.split("Sink Input #")[1:]:
            lines = block.splitlines()
            if not lines:
                continue
            idx = lines[0].strip().split()[0] if lines[0].strip() else ""
            if not idx.isdigit() or idx in own:
                continue
            cur_sink = None
            for line in lines:
                s = line.strip()
                if s.startswith("Sink:"):
                    cur_sink = int(s.split(":", 1)[1].strip())
                    break
            if cur_sink is not None and cur_sink != to_sink:
                result.append(idx)
        return result

    def _sink_index(self, name):
        for line in pactl("list", "short", "sinks").stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1] == name:
                return int(parts[0])
        return None

    def route(self):
        """Move every other currently playing stream onto the EQ sink."""
        target = self._sink_index(SINK_NAME)
        if target is None:
            return
        for idx in self._sink_input_indices_to_move(target):
            pactl("move-sink-input", idx, SINK_NAME)

    def unroute(self):
        if not self.output_sink:
            return
        target = self._sink_index(self.output_sink)
        if target is None:
            return
        for idx in self._sink_input_indices_to_move(target):
            pactl("move-sink-input", idx, self.output_sink)

    # ------------------------------------------------------------------
    def pump(self, engine, stop_event):
        nbytes = BLOCK * CHANNELS * 4
        self._pump_started.set()
        self._pump_done.clear()
        try:
            if self._mode == "pulse":
                self._pump_pulse(engine, stop_event, nbytes)
            else:
                self._pump_subprocess(engine, stop_event, nbytes)
        except Exception as exc:                      # noqa: BLE001
            self.error = str(exc)
        finally:
            self.alive = False
            self._pump_done.set()

    def _pump_pulse(self, engine, stop_event, nbytes):
        lib = self._lib
        rec, play = self._rec, self._play
        inbuf = ctypes.create_string_buffer(nbytes)
        while not (stop_event.is_set() or self._pump_stop.is_set()):
            err = ctypes.c_int(0)
            if lib.pa_simple_read(rec, inbuf, nbytes, ctypes.byref(err)) < 0:
                raise AudioError(f"Error reading audio from the sound server (error {err.value}).")
            data = engine.process(inbuf.raw)
            err = ctypes.c_int(0)
            if lib.pa_simple_write(play, data, nbytes, ctypes.byref(err)) < 0:
                raise AudioError(f"Error writing audio to the sound server (error {err.value}).")

    def _pump_subprocess(self, engine, stop_event, nbytes):
        try:
            while not (stop_event.is_set() or self._pump_stop.is_set()):
                raw = self._rec.stdout.read(nbytes)
                if not raw or len(raw) < nbytes:
                    break
                data = engine.process(raw)
                self._play.stdin.write(data)
                self._play.stdin.flush()
        except Exception as exc:                      # noqa: BLE001
            self.error = str(exc)
        finally:
            if not (stop_event.is_set() or self._pump_stop.is_set()):
                self.alive = False

    # ------------------------------------------------------------------
    def stop(self):
        if self._stopped:
            return
        self._stopped = True
        self.alive = False
        self._pump_stop.set()
        try:
            if self.module_id:
                pactl("set-default-sink", self.output_sink or "")
                self.unroute()
        except Exception:                             # noqa: BLE001
            pass

        if self._mode == "proc":
            for proc in (self._rec, self._play):
                if proc is not None and proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:                 # noqa: BLE001
                        try:
                            proc.kill()
                        except Exception:             # noqa: BLE001
                            pass

        # Wait until the pump is out of libpulse calls before freeing the
        # handles; freeing a simple stream while another thread is blocked
        # inside it is not safe.  On a healthy graph it exits at the next
        # 10 ms block.  If it is truly wedged we intentionally leak the two
        # handles and let process exit close the connection.
        if self._mode == "pulse" and self._pump_started.is_set() \
                and not self._pump_done.is_set():
            self._pump_done.wait(timeout=1.5)

        if self._mode == "pulse" and self._pump_done.is_set():
            lib = self._lib
            if lib is not None:
                for handle in (self._play, self._rec):
                    if handle:
                        try:
                            lib.pa_simple_free(handle)
                        except Exception:             # noqa: BLE001
                            pass
        self._rec = None
        self._play = None
        self._lib = None
        self._mode = None

        if self.module_id:
            pactl("unload-module", self.module_id)
            self.module_id = None
