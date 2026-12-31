"""Loaded at interpreter start by every Python process `verification violate` runs, through
PYTHONPATH: records which code ran, in the test process and in every child it starts.

A pipeline runner that starts each stage as `python stage.py` runs the producer in a child
process; a trace of the test process alone reports such a producer as never executed.

When $VERIFICATION_TRACE_DIR is set, each process writes <pid>.json there at exit:
    {"functions": [[file, name], ...], "lines": [[file, line], ...], "opened": [file, ...]}
Functions are every Python function or module body that started. Lines are recorded only for
the file:line pairs listed in $VERIFICATION_TRACE_LINES (comma-separated), which is where a
code mutation was applied. Opened lists which of the files in $VERIFICATION_TRACE_OPENS
(separated by os.pathsep) the process opened, as the interpreter's `open` audit event reports
it: through open(), io, pathlib or os.open, which covers the csv module and pandas. A reader
that opens the file in native code, such as Polars or pyarrow, raises no such event; violate
sees those through the file's access time. A child started with its own env keeps the trace, because subprocess.Popen
adds the trace variables back. A Python child started with -S, -I or -E would not load this
module, so subprocess.Popen starts it through _verification_bootstrap.py, which loads it and
then runs the child's target unchanged. A child that ends with os._exit (a multiprocessing
worker), is killed, or is started by os.exec*/os.posix_spawn with a scrubbed environment writes
nothing. Any sitecustomize later on sys.path still runs.
"""

import atexit
import importlib.util
import json
import os
import sys

_functions = set()
_lines = set()
_watched = {}
_opened = set()


def _watch():
    for item in filter(None, os.environ.get("VERIFICATION_TRACE_LINES", "").split(",")):
        path, _, line = item.rpartition(":")
        _watched.setdefault(os.path.realpath(path), set()).add(int(line))


def _start_monitoring():
    mon = sys.monitoring
    tool = next(t for t in range(6) if mon.get_tool(t) is None)
    mon.use_tool_id(tool, "verification-trace")

    def on_start(code, offset):
        _functions.add((os.path.realpath(code.co_filename), code.co_name))
        return mon.DISABLE

    def on_line(code, line):
        lines = _watched.get(os.path.realpath(code.co_filename))
        if lines and line in lines:
            _lines.add((os.path.realpath(code.co_filename), line))
        return mon.DISABLE

    mon.register_callback(tool, mon.events.PY_START, on_start)
    events = mon.events.PY_START
    if _watched:
        mon.register_callback(tool, mon.events.LINE, on_line)
        events |= mon.events.LINE
    mon.set_events(tool, events)


def _start_tracing():
    def local(frame, event, arg):
        if event == "line":
            path = os.path.realpath(frame.f_code.co_filename)
            if frame.f_lineno in _watched.get(path, ()):
                _lines.add((path, frame.f_lineno))
        return local

    def call(frame, event, arg):
        path = os.path.realpath(frame.f_code.co_filename)
        _functions.add((path, frame.f_code.co_name))
        return local if path in _watched else None

    sys.settrace(call)


def _watch_opens():
    files = {
        os.path.realpath(p)
        for p in os.environ.get("VERIFICATION_TRACE_OPENS", "").split(os.pathsep)
        if p
    }
    if not files:
        return
    names = {os.path.basename(p) for p in files}

    def hook(event, args):
        if event != "open" or isinstance(args[0], int):
            return
        try:
            path = os.fsdecode(args[0])
            if os.path.basename(path) in names:
                path = os.path.realpath(os.path.join(os.getcwd(), path))
                if path in files:
                    _opened.add(path)
        except Exception:  # an exception here would fail the open it observes
            pass

    sys.addaudithook(hook)


def _dump(directory):
    with open(os.path.join(directory, f"{os.getpid()}.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {"functions": sorted(_functions), "lines": sorted(_lines), "opened": sorted(_opened)},
            fh,
        )


def _propagate():
    """Children started with an explicit env (a test helper that passes only PATH and its own
    variables) would otherwise drop the trace: add the trace variables and this directory back."""
    import subprocess

    here = os.path.dirname(os.path.realpath(__file__))
    keys = ("VERIFICATION_TRACE_DIR", "VERIFICATION_TRACE_LINES", "VERIFICATION_TRACE_OPENS")

    class Popen(subprocess.Popen):
        def __init__(self, args, *rest, env=None, **kwargs):
            if not kwargs.get("shell"):
                args = _through_bootstrap(args, here)
            if env is not None:
                env = dict(env)
                for key in keys:
                    env.setdefault(key, os.environ.get(key, ""))
                paths = [x for x in env.get("PYTHONPATH", "").split(os.pathsep) if x]
                if here not in paths:
                    env["PYTHONPATH"] = os.pathsep.join([here, *paths])
            super().__init__(args, *rest, env=env, **kwargs)

    subprocess.Popen = Popen


_UNTRACED = set("SIE")  # options under which the interpreter does not load this module


def _is_python(program):
    program = os.fspath(program)
    if isinstance(program, bytes):
        return False
    if os.path.realpath(program) == os.path.realpath(sys.executable):
        return True
    name = os.path.basename(program)
    return name.startswith("python") and not name[6:].strip("0123456789.")


def _through_bootstrap(args, here):
    """`args` restarted through _verification_bootstrap.py when it starts Python with an option
    that keeps this module from loading; otherwise unchanged."""
    if not isinstance(args, (list, tuple)) or not args or not _is_python(args[0]):
        return args
    args = list(args)
    options, flags, i = [], set(), 1
    while i < len(args):
        arg = args[i]
        if not isinstance(arg, str) or not arg.startswith("-") or arg == "-":
            break
        if arg.startswith("--"):
            taken = 2 if arg == "--check-hash-based-pycs" else 1
            options += args[i : i + taken]
            i += taken
            continue
        for j, ch in enumerate(arg[1:], 1):
            if ch in "cm":
                if j > 1:
                    options.append(arg[:j])
                if arg[j + 1 :]:
                    value, rest = arg[j + 1 :], args[i + 1 :]
                elif i + 1 < len(args):
                    value, rest = args[i + 1], args[i + 2 :]
                else:
                    return args
                if not flags & _UNTRACED:
                    return args
                bootstrap = os.path.join(here, "_verification_bootstrap.py")
                return [args[0], *options, bootstrap, "-" + ch, value, *rest]
            if ch in "WX":
                taken = 1 if arg[j + 1 :] else 2
                options += args[i : i + taken]
                i += taken
                break
            flags.add(ch)
        else:
            options.append(arg)
            i += 1
    if i >= len(args) or args[i] == "-" or not flags & _UNTRACED:
        return args
    bootstrap = os.path.join(here, "_verification_bootstrap.py")
    return [args[0], *options, bootstrap, "--", args[i], *args[i + 1 :]]


def _chain():
    """Run the sitecustomize this module shadows, if one is further down sys.path."""
    here = os.path.dirname(os.path.realpath(__file__))
    for entry in sys.path:
        if not entry or os.path.realpath(entry) == here:
            continue
        candidate = os.path.join(entry, "sitecustomize.py")
        if os.path.isfile(candidate):
            spec = importlib.util.spec_from_file_location("_shadowed_sitecustomize", candidate)
            spec.loader.exec_module(importlib.util.module_from_spec(spec))
            return


_directory = os.environ.get("VERIFICATION_TRACE_DIR")
if _directory and os.path.isdir(_directory):
    _watch()
    _watch_opens()
    if hasattr(sys, "monitoring"):
        _start_monitoring()
    else:
        _start_tracing()
    atexit.register(_dump, _directory)
    _propagate()
if __name__ == "sitecustomize":
    _chain()
