"""Start the trace in a Python child whose options keep the interpreter from loading it, then run
the child's target as the interpreter would have.

`sitecustomize.py` restarts such a child (`python -S`, `-I` or `-E`: no `site`, or PYTHONPATH
ignored) as

    python <its options> _verification_bootstrap.py -m MODULE | -c CODE | -- SCRIPT  [ARGS]

The options stay, so `site` stays unloaded and the environment stays ignored. The target sees
the sys.path[0], sys.argv, __name__ and __file__ it would have seen started directly.
"""

import importlib.util
import os
import sys
import types


def _start_trace():
    here = os.path.dirname(os.path.realpath(__file__))
    spec = importlib.util.spec_from_file_location(
        "_verification_trace", os.path.join(here, "sitecustomize.py")
    )
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    prefix = os.environ.get("PYTHONPYCACHEPREFIX")
    if sys.flags.ignore_environment and prefix:
        # violate's fresh bytecode cache, which -E and -I would otherwise drop
        sys.pycache_prefix = prefix


def _run(mode, target, args):
    import runpy
    import zipfile

    if not (getattr(sys.flags, "safe_path", False) or sys.flags.isolated):
        sys.path[0] = {"-m": os.getcwd(), "-c": ""}.get(
            mode, os.path.dirname(os.path.realpath(target))
        )
    if mode == "-m":
        sys.argv = [target, *args]
        runpy.run_module(target, run_name="__main__", alter_sys=True)
    elif mode == "-c":
        sys.argv = ["-c", *args]
        main = types.ModuleType("__main__")
        sys.modules["__main__"] = main
        exec(compile(target, "<string>", "exec"), main.__dict__)
    elif os.path.isfile(target) and not zipfile.is_zipfile(target):
        # Python gives a script an absolute __file__ and keeps argv[0] as typed; run_path would
        # set both to the path it is given.
        sys.argv = [target, *args]
        path = os.path.abspath(target)
        with open(path, "rb") as fh:
            code = compile(fh.read(), path, "exec")
        main = types.ModuleType("__main__")
        main.__file__ = path
        sys.modules["__main__"] = main
        exec(code, main.__dict__)
    else:  # a directory or zip file with a __main__.py
        sys.argv = [target, *args]
        runpy.run_path(target, run_name="__main__")


_start_trace()
_run(sys.argv[1], sys.argv[2], sys.argv[3:])
