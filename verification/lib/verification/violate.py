"""`verification violate`: run a test against its violated variant and against correct code.

A declaration (JSON) names the test and how its violation arises:

    {
      "test": "tests/test_bars.py::test_gap",
      "root": "<repository the test runs in>",
      "command": ["uv", "run", "pytest"],
      "producer": "src/bars.py",
      "variant": {"mutation": {"file": "src/bars.py", "old": "...", "new": "..."}}
                 | {"perturbation": "drop_window"}
                 | {"data_edit": {"file": "tables/x.csv", "old": "...", "new": "..."}},
      "fixture": "<the data both runs read>"
    }

A data edit is the violation of a file written by hand, such as a table of records transcribed
from primary sources, which no code produces: the declaration names no producer. The edit is
applied to the file's bytes for the violated run and the original bytes are written back
afterwards, also when that run crashes. In place of the producer criterion, both runs must
open the edited file, so a test that reads another copy, or none, is rejected. An open counts
when Python's `open` audit event reports it (open(), io, pathlib, os.open: the csv module and
pandas) or when the file's access time, set to 0 before each run, has moved after it (a reader
in native code, such as Polars or pyarrow). Where the filesystem keeps no access times
(noatime) and no Python open was seen, the tool reports that it cannot tell. Another process
reading the file during a run counts as an open.

Instead of `fixture`, a declaration may list `fixtures`, smallest first:

      "fixtures": [
        {"name": "2015", "files": {"tests/fixtures/x.parquet": "<reduced copy>"}},
        {"name": "committed", "files": {}}
      ]

For each, its files are copied over their targets for both runs and restored afterwards. The
first fixture on which both runs hold is the one the test is accepted on; a reduction that
dropped the rows the violation needs is rejected and the next larger fixture is tried (criterion
8). A reduced copy may be at most 10 MB unless the fixture is marked `"full": true`.

The test is run twice. In the correct run it must pass. In the violated run it must fail as a
test failure (pytest exit 1), not as a crash. In both runs the producer must execute, so the
violated input comes from the producing code rather than from a frame built by hand. A
mutation's new lines must execute in the violated run; a mutation that only deletes code leaves
no line there, so the lines it deletes must execute in the correct run. A perturbation must be
called in the violated run, from
`ml4t.diagnostic.evaluation.violations`. The test reads $VERIFICATION_VARIANT ("correct" or
"violated") when its variant is a perturbation; a mutation is applied to the file and needs no
cooperation from the test.

The trace covers every Python process the test run starts, so a producer that a pipeline
runner executes as a stage subprocess counts as run. It records which functions ran, not which
object reached the check. A test that calls
the producer and then hands the check a frame it built anyway is not caught here; reviewing the
declared test is still required.
"""

import glob
import json
import os
import shutil
import subprocess
import tempfile

TRACE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "trace")
PERTURBATIONS_FILE = os.path.join("diagnostic", "evaluation", "violations.py")
TEST_FAILED = 1
FIXTURE_LIMIT = 10 * 1024 * 1024


def load(path):
    with open(path, encoding="utf-8") as fh:
        decl = json.load(fh)
    here = os.path.dirname(os.path.abspath(path))
    decl["root"] = os.path.normpath(os.path.join(here, os.path.expanduser(decl.get("root") or ".")))
    decl.setdefault("command", ["python", "-m", "pytest"])
    return decl


def _abs(decl, rel):
    return os.path.realpath(os.path.join(decl["root"], os.path.expanduser(rel)))


def validate(decl):
    """Everything wrong with the declaration, found before anything runs or is edited."""
    problems = []
    variant = decl.get("variant")
    edits_data = isinstance(variant, dict) and set(variant) == {"data_edit"}
    for field in ("test", "variant") if edits_data else ("test", "producer", "variant"):
        if not decl.get(field):
            problems.append(f"declaration: {field} missing")
    if edits_data and decl.get("producer"):
        problems.append("declaration: a data_edit violates a file no code produces; drop producer")
    if bool(decl.get("fixture")) == bool(decl.get("fixtures")):
        problems.append("declaration: give exactly one of fixture or fixtures")
    if problems:
        return problems
    for fx in _fixtures(decl):
        problems += _fixture_problems(decl, fx)
    if not edits_data and not os.path.isfile(_abs(decl, decl["producer"])):
        problems.append(f"producer {decl['producer']} does not exist under {decl['root']}")
    if edits_data:
        problems += _data_edit_problems(decl, variant["data_edit"])
    elif set(variant) == {"mutation"}:
        m = variant["mutation"]
        path = _abs(decl, m.get("file", ""))
        if not os.path.isfile(path):
            problems.append(f"mutation file {m.get('file')!r} does not exist")
        else:
            with open(path, encoding="utf-8") as fh:
                count = fh.read().count(m.get("old") or "\0")
            if count != 1:
                problems.append(
                    f"mutation text occurs {count} times in {m['file']}; need exactly 1"
                )
    elif set(variant) != {"perturbation"} or not variant["perturbation"]:
        problems.append("variant: give exactly one of mutation, perturbation or data_edit")
    return problems


def _data_edit_problems(decl, edit):
    """The edit's text must occur exactly once in the file each fixture puts in place."""
    if not isinstance(edit, dict) or not edit.get("file") or not edit.get("old"):
        return ["data_edit: needs file, old and new"]
    if not isinstance(edit.get("new"), str):
        return ["data_edit: needs file, old and new"]
    target = _abs(decl, edit["file"])
    if not os.path.isfile(target):
        return [f"data_edit file {edit['file']!r} does not exist"]
    problems = []
    for fx in _fixtures(decl):
        if not isinstance(fx.get("files"), dict):
            continue
        sources = [_abs(decl, s) for t, s in fx["files"].items() if _abs(decl, t) == target]
        source = sources[0] if sources else target
        if not os.path.isfile(source):
            continue
        count = _read_keeping_times(source).count(edit["old"].encode())
        if count != 1:
            where = f" (fixture {fx.get('name')})" if sources else ""
            problems.append(
                f"data_edit text occurs {count} times in {edit['file']}{where}; need exactly 1"
            )
    return problems


def _fixtures(decl):
    if decl.get("fixtures"):
        return decl["fixtures"]
    return [{"name": decl["fixture"], "files": {}}]


def _fixture_problems(decl, fx):
    name = fx.get("name")
    if not name or not isinstance(fx.get("files"), dict):
        return [f"fixture {name or '?'}: needs a name and a files map"]
    problems = []
    for target, source in fx["files"].items():
        if not os.path.isfile(_abs(decl, target)):
            problems.append(f"fixture {name}: target {target} does not exist")
        source = _abs(decl, source)
        if not os.path.isfile(source):
            problems.append(f"fixture {name}: {os.path.basename(source)} does not exist")
        elif not fx.get("full") and os.path.getsize(source) > FIXTURE_LIMIT:
            problems.append(f"fixture {name}: {os.path.basename(source)} is over 10 MB")
    return problems


def _swap(decl, files):
    """Copy each source over its target; return what to restore."""
    saved = []
    try:
        for target, source in files.items():
            target = _abs(decl, target)
            with open(target, "rb") as fh:
                saved.append((target, fh.read()))
            shutil.copyfile(_abs(decl, source), target)
    except BaseException:
        _restore(saved)
        raise
    return saved


def _restore(saved):
    for target, data in saved:
        with open(target, "wb") as fh:
            fh.write(data)


def _deletes(new):
    return not new.strip()


def _mutated_lines(text, old, new):
    """1-based lines to watch: for a deletion, the lines it deletes, in the original text; else
    the lines of its new code, in the mutated text. Both start where `old` starts."""
    first = text.count("\n", 0, text.index(old)) + 1
    code = old if _deletes(new) else new
    return list(range(first, first + code.count("\n") + (0 if code.endswith("\n") else 1)))


def _run(decl, variant, watch_lines, watch_opens=()):
    """Run the test once. Every Python process it starts, the test process and any stage it
    launches as a child, loads trace/sitecustomize.py and records what it executed and which
    of `watch_opens` it opened."""
    trace_dir = tempfile.mkdtemp(prefix="verification-trace-")
    env = {
        **os.environ,
        "VERIFICATION_VARIANT": variant,
        "VERIFICATION_TRACE_DIR": trace_dir,
        "VERIFICATION_TRACE_LINES": ",".join(f"{p}:{n}" for p, n in watch_lines),
        "VERIFICATION_TRACE_OPENS": os.pathsep.join(watch_opens),
        "PYTHONPATH": os.pathsep.join(filter(None, [TRACE_DIR, os.environ.get("PYTHONPATH")])),
        # Bytecode compiled afresh for every run: Python reuses a cached pyc whose recorded
        # mtime and size match the source, so a same-size mutation written in the same second
        # as the original would run the original.
        "PYTHONPYCACHEPREFIX": os.path.join(trace_dir, "pycache"),
    }
    cmd = [*decl["command"], "-p", "no:cacheprovider", decl["test"]]
    functions, lines, opened = set(), set(), set()
    try:
        proc = subprocess.run(cmd, cwd=decl["root"], env=env, capture_output=True, text=True)
        for path in glob.glob(os.path.join(trace_dir, "*.json")):
            try:
                with open(path, encoding="utf-8") as fh:
                    trace = json.load(fh)
            except (OSError, ValueError):
                continue
            functions |= {tuple(f) for f in trace["functions"]}
            lines |= {tuple(x) for x in trace["lines"]}
            opened |= set(trace.get("opened", ()))
    finally:
        shutil.rmtree(trace_dir, ignore_errors=True)
    return proc, functions, lines, opened


def run_once(decl, variant):
    """Run the test once on the code as it stands, without judging it."""
    return _run(decl, variant, [])[0]


def _producer_ran(functions, producer):
    """A function of the producer ran. Importing it runs only its module body, which emits
    nothing, so a test that imports the producer and checks a hand-built frame does not count."""
    return any(path == producer and name != "<module>" for path, name in functions)


def violate(decl):
    """Return (verdict lines, problems). No problems means the test satisfies criterion 7, on
    the first fixture where both runs hold."""
    problems = validate(decl)
    if problems:
        return [], problems
    fixtures = _fixtures(decl)
    report = [f"test: {decl['test']}"]
    rejected = []
    for fx in fixtures:
        saved = _swap(decl, fx["files"])
        try:
            lines, problems = _judge(decl)
        finally:
            _restore(saved)
        if not problems or decl.get("fixture"):
            return report + [f"fixture (both runs): {fx['name']}", *lines], problems
        report.append(f"fixture {fx['name']}: rejected: {'; '.join(problems)}")
        rejected += [f"fixture {fx['name']}: {p}" for p in problems]
    return report, ["no fixture satisfies both runs", *rejected]


def _judge(decl):
    """Both runs on whatever fixture is in place."""
    if "data_edit" in decl["variant"]:
        return _judge_data_edit(decl)
    problems = []
    producer = _abs(decl, decl["producer"])
    variant = decl["variant"]
    report = []

    m = variant.get("mutation")
    deletes, watch = False, []
    if m:
        path = _abs(decl, m["file"])
        with open(path, encoding="utf-8") as fh:
            original = fh.read()
        deletes = _deletes(m["new"])
        watch = [(path, n) for n in _mutated_lines(original, m["old"], m["new"])]

    correct, functions, reached, _ = _run(decl, "correct", watch if deletes else [])
    report.append(f"correct run: exit {correct.returncode}")
    if correct.returncode != 0:
        problems.append(f"the test fails on correct code (exit {correct.returncode})")
    if not _producer_ran(functions, producer):
        problems.append(f"correct run: producer {decl['producer']} never executed")

    if m:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(original.replace(m["old"], m["new"], 1))
        try:
            violated, functions, lines, _ = _run(decl, "violated", [] if deletes else watch)
        finally:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(original)
        if deletes and not reached:
            problems.append(
                f"correct run: the lines the mutation deletes from {m['file']} never executed"
            )
        elif not deletes and not lines:
            problems.append(f"violated run: the mutated lines of {m['file']} never executed")
    else:
        violated, functions, _, _ = _run(decl, "violated", [])
        name = variant["perturbation"]
        called = any(p.endswith(PERTURBATIONS_FILE) and f == name for p, f in functions)
        if not called:
            problems.append(f"violated run: perturbation {name} was never called")
    report.append(f"violated run: exit {violated.returncode}")
    problems += _violated_exit_problems(violated)
    if not _producer_ran(functions, producer):
        problems.append(
            f"violated run: producer {decl['producer']} never executed, so the violated input "
            "was not produced by the producing code"
        )
    return report, problems


def _violated_exit_problems(violated):
    if violated.returncode == 0:
        return ["the test passes on the violated variant: it cannot catch this violation"]
    if violated.returncode != TEST_FAILED:
        return [
            f"the violated run ended with exit {violated.returncode}, not a test failure: "
            "the variant broke the run instead of reaching the test"
        ]
    return []


def _judge_data_edit(decl):
    """Both runs of a data edit: the test passes on the file as it is, fails on the edited
    bytes, and opens the file in both. The original bytes, access and modification times are
    back afterwards, also when a run crashes."""
    edit = decl["variant"]["data_edit"]
    path = _abs(decl, edit["file"])
    before = os.stat(path)
    original = _read_keeping_times(path)
    edited = original.replace(edit["old"].encode(), edit["new"].encode(), 1)
    try:
        correct, correct_opened = _run_watching(decl, "correct", path)
        with open(path, "wb") as fh:
            fh.write(edited)
        violated, violated_opened = _run_watching(decl, "violated", path)
    finally:
        with open(path, "wb") as fh:
            fh.write(original)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    report = [
        f"correct run: exit {correct.returncode}",
        f"violated run: exit {violated.returncode}",
    ]
    problems = []
    if correct.returncode != 0:
        problems.append(f"the test fails on the committed data (exit {correct.returncode})")
    problems += _violated_exit_problems(violated)
    atime_kept = None
    for run, opened in (("correct", correct_opened), ("violated", violated_opened)):
        if opened:
            continue
        if atime_kept is None:
            atime_kept = _access_time_kept(os.path.dirname(path))
        if atime_kept:
            problems.append(f"{run} run: the test never opened {edit['file']}")
        else:
            problems.append(
                f"{run} run: cannot tell whether the test opened {edit['file']}: no Python open "
                "of it was seen, and its filesystem does not keep access times (noatime), "
                "which is how a native reader's open is seen"
            )
    return report, problems


def _read_keeping_times(path):
    """The file's bytes, with the access time this read may move put back: violate's own reads
    leave a table's times as they were."""
    st = os.stat(path)
    with open(path, "rb") as fh:
        data = fh.read()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    return data


def _run_watching(decl, variant, path):
    """Run the test and report whether it opened `path`: through Python's `open` audit event,
    or, for a reader in native code, by its access time moving off 0. The modification time
    stays, so relatime updates an access time older than it on the first read."""
    os.utime(path, ns=(0, os.stat(path).st_mtime_ns))
    proc, _, _, opened = _run(decl, variant, [], [path])
    return proc, path in opened or os.stat(path).st_atime_ns != 0


def _access_time_kept(directory):
    """Whether a read moves the access time on the filesystem holding `directory`, probed on a
    file of its own there (a noatime mount never moves it)."""
    fd, probe = tempfile.mkstemp(prefix=".verification-atime-", dir=directory)
    try:
        os.write(fd, b"x")
        os.close(fd)
        os.utime(probe, ns=(0, os.stat(probe).st_mtime_ns))
        with open(probe, "rb") as fh:
            fh.read()
        return os.stat(probe).st_atime_ns != 0
    finally:
        os.unlink(probe)
