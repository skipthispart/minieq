"""Argument parsing, dependency checks and application wiring."""

import argparse
import atexit
import importlib
import signal
import sys
import threading

from .config import APP_NAME, VERSION, VOL_MIN, VOL_MAX, VOL_UNITY


def _check_python_deps():
    missing = []
    for mod, pkg in (("numpy", "python3-numpy"),
                     ("scipy", "python3-scipy"),
                     ("tkinter", "python3-tk")):
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        sys.stderr.write(
            "Missing dependencies:\n  " + " ".join(missing) + "\n\n"
            "Debian/Ubuntu : sudo apt install python3-numpy python3-scipy "
            "python3-tk pulseaudio-utils\n"
            "Fedora        : sudo dnf install python3-numpy python3-scipy "
            "python3-tkinter pulseaudio-utils\n"
            "Arch          : sudo pacman -S python-numpy python-scipy tk libpulse\n"
        )
        sys.exit(1)


def _acquire_instance_lock():
    """Refuse to start a second MiniEQ: two copies would fight over the
    default sink and unload each other's null sink."""
    import fcntl
    import os
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    path = os.path.join(runtime, f"minieq-{os.getuid()}.lock")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
    except OSError:
        return None
    try:
        handle = os.fdopen(fd, "r+")
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return None
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    try:
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
    except OSError:
        pass
    return handle


def _parser():
    p = argparse.ArgumentParser(
        prog="minieq",
        description=f"{APP_NAME} - system-wide equalizer, loudness booster and concert-hall reverb",
    )
    p.add_argument("--sink", metavar="NAME", default=None,
                   help="output sink to play into (default: current default sink)")
    p.add_argument("--list-sinks", action="store_true", help="list output sinks and exit")
    p.add_argument("--volume", type=int, default=VOL_UNITY, metavar="PCT",
                   help=f"initial volume {VOL_MIN}..{VOL_MAX} (default {VOL_UNITY})")
    p.add_argument("--no-topmost", action="store_true", help="do not keep window on top")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    return p


def main(argv=None):
    args = _parser().parse_args(argv)

    from .audio import AudioGraph, AudioError, list_sinks, have_tools

    if args.list_sinks:
        missing = have_tools()
        if missing:
            sys.stderr.write("PulseAudio tools are not installed: " + ", ".join(missing) + "\n")
            return 1
        for name in list_sinks():
            print(name)
        return 0

    _check_python_deps()

    instance_lock = _acquire_instance_lock()
    if instance_lock is None:
        sys.stderr.write("MiniEQ is already running.\n")
        return 1

    from .dsp import Engine
    from .ui import MiniEQWindow

    pct = max(VOL_MIN, min(VOL_MAX, args.volume))
    engine = Engine()
    engine.target_gain = pct / 100.0

    graph = AudioGraph(sink=args.sink)
    try:
        graph.start()
    except AudioError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    stop_event = threading.Event()
    atexit.register(graph.stop)

    def _sig(_signum, _frame):
        stop_event.set()

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)

    worker = threading.Thread(target=graph.pump, args=(engine, stop_event), daemon=True)
    worker.start()

    win = MiniEQWindow(engine, graph, stop_event, topmost=not args.no_topmost)
    win.set_volume(pct)
    try:
        win.mainloop()
    finally:
        stop_event.set()
        graph.stop()
        worker.join(timeout=1.0)
    return 0
