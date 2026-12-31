"""`verification violate` against a small repository with a producing module and its tests.

Each rejected case is a test as it is actually written: a check handed a frame built by hand,
a check that repeats the producer's own assignment, a mutation that never runs, a perturbation
the test never applies, and a mutation that breaks the import instead of reaching the test.
"""

import importlib.util
import json
import os
import py_compile
import subprocess
import sys

import pytest

BIN = os.path.join(os.path.dirname(__file__), "..", "bin", "verification")
TRACE_DIR = os.path.join(os.path.dirname(__file__), "..", "lib", "trace")

OBSERVATIONS = '''\
BAR = 1


def build(raw):
    """Hourly bars, one per input hour, stamped at the open."""
    return [{"t": t, "close_t": t + BAR, "price": p} for t, p in sorted(raw)]


def unused():
    return 0
'''

LABELS = '''\
def label(obs, horizon):
    """Exit the bar exactly `horizon` hours later; no exit across a gap."""
    by_time = {o["t"]: o for o in obs}
    out = []
    for o in obs:
        exit_bar = by_time.get(o["t"] + horizon)
        if exit_bar is not None:
            out.append({"t": o["t"], "exit_t": exit_bar["t"]})
    return out
'''

PERTURB = """\
def drop_window(obs, start, end):
    kept = [o for o in obs if not start <= o["t"] < end]
    if len(kept) == len(obs):
        raise ValueError("nothing to remove")
    return kept
"""

TESTS = """\
import os

import observations
from labels import label
from ml4t.diagnostic.evaluation.violations import drop_window

RAW = [(t, 100.0 + t) for t in range(48) if not 20 <= t < 23]


def test_labels_span_the_horizon():
    labels = label(observations.build(RAW), 2)
    assert labels and all(x["exit_t"] - x["t"] == 2 for x in labels)


def test_check_on_a_hand_built_frame():
    labels = label([{"t": 0, "price": 1.0}, {"t": 3, "price": 1.0}], 3)
    assert all(x["exit_t"] - x["t"] == 3 for x in labels)


def test_bar_closes_one_bar_after_it_opens():
    obs = observations.build(RAW)
    assert all(o["close_t"] == o["t"] + observations.BAR for o in obs)


def no_gaps(obs):
    assert all(b["t"] - a["t"] == 1 for a, b in zip(obs, obs[1:]))


def test_gap_check_on_perturbed_bars():
    obs = observations.build([(t, 1.0) for t in range(48)])
    if os.environ.get("VERIFICATION_VARIANT") == "violated":
        obs = drop_window(obs, 10, 13)
    no_gaps(obs)


def test_gap_check_swapping_in_a_built_frame():
    if os.environ.get("VERIFICATION_VARIANT") == "violated":
        obs = drop_window([{"t": 0}, {"t": 2}, {"t": 3}], 1, 3)
    else:
        obs = observations.build([(t, 1.0) for t in range(48)])
    no_gaps(obs)


def test_gap_check_that_never_perturbs():
    no_gaps(observations.build([(t, 1.0) for t in range(48)]))


def test_labels_span_the_horizon_on_the_bars_file():
    import json

    with open("bars.json") as fh:
        raw = [tuple(x) for x in json.load(fh)]
    labels = label(observations.build(raw), 2)
    assert labels and all(x["exit_t"] - x["t"] == 2 for x in labels)


def test_labels_from_the_stage_script():
    import json
    import subprocess
    import sys

    run = subprocess.run([sys.executable, "stage.py"], capture_output=True, text=True, check=True)
    labels = json.loads(run.stdout)
    assert labels and all(x["exit_t"] - x["t"] == 2 for x in labels)


def test_labels_from_the_stage_script_in_a_clean_environment():
    import json
    import subprocess
    import sys

    run = subprocess.run(
        [sys.executable, "stage.py"],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    labels = json.loads(run.stdout)
    assert labels and all(x["exit_t"] - x["t"] == 2 for x in labels)


def test_labels_from_the_stage_script_without_site():
    import json
    import subprocess
    import sys

    run = subprocess.run(
        [sys.executable, "-S", "stage.py"], capture_output=True, text=True, check=True
    )
    labels = json.loads(run.stdout)
    assert labels and all(x["exit_t"] - x["t"] == 2 for x in labels)


def test_labels_from_the_stage_script_ignoring_the_environment():
    import json
    import subprocess
    import sys

    run = subprocess.run(
        [sys.executable, "-E", "stage.py"], capture_output=True, text=True, check=True
    )
    labels = json.loads(run.stdout)
    assert labels and all(x["exit_t"] - x["t"] == 2 for x in labels)
"""

STAGE = '''\
"""Run as its own process, as a pipeline runner starts each stage."""
import json

import observations
from labels import label

RAW = [(t, 100.0 + t) for t in range(48) if not 20 <= t < 23]
print(json.dumps(label(observations.build(RAW), 2)))
'''

BARS = json.dumps([[t, 100.0 + t] for t in range(48) if not 20 <= t < 23])

ROW_LABEL = {
    "file": "labels.py",
    "old": '        exit_bar = by_time.get(o["t"] + horizon)\n',
    "new": "        i = obs.index(o)\n"
    "        exit_bar = obs[i + horizon] if i + horizon < len(obs) else None\n",
}


@pytest.fixture
def repo(tmp_path):
    files = {
        "observations.py": OBSERVATIONS,
        "labels.py": LABELS,
        "stage.py": STAGE,
        "bars.json": BARS,
        "test_pipeline.py": TESTS,
        "ml4t/__init__.py": "",
        "ml4t/diagnostic/__init__.py": "",
        "ml4t/diagnostic/evaluation/__init__.py": "",
        "ml4t/diagnostic/evaluation/violations.py": PERTURB,
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return tmp_path


def violate(repo, test, variant, producer="observations.py", fixtures=None):
    decl = {
        "test": f"test_pipeline.py::{test}",
        "root": str(repo),
        "command": [sys.executable, "-m", "pytest", "-q"],
        "producer": producer,
        "variant": variant,
    }
    if fixtures is None:
        decl["fixture"] = "RAW in test_pipeline.py"
    else:
        decl["fixtures"] = fixtures
    path = repo / "violation.json"
    path.write_text(json.dumps(decl))
    env = {**os.environ, "PYTHONPATH": str(repo)}
    return subprocess.run(
        [sys.executable, BIN, "violate", str(path)], capture_output=True, text=True, env=env
    )


def test_row_counted_horizon_on_gapped_bars_is_accepted(repo):
    r = violate(repo, "test_labels_span_the_horizon", {"mutation": ROW_LABEL})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "fixture (both runs): RAW in test_pipeline.py" in r.stdout
    assert "violated run: exit 1" in r.stdout
    assert (repo / "labels.py").read_text() == LABELS


def test_mutation_is_seen_past_cached_bytecode_of_the_original(repo):
    # Prevents: the violated run loading cached bytecode of the unmutated module, so a test
    # that catches the mutation is reported as passing on it. Python reuses a timestamp pyc
    # whose recorded mtime and size match the source, which a same-size mutation written in
    # the second the original was last written does; a hash pyc that is never checked stands
    # in for that cache here, deterministically.
    source = str(repo / "labels.py")
    py_compile.compile(
        source,
        cfile=importlib.util.cache_from_source(source),
        doraise=True,
        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
    )
    r = violate(repo, "test_labels_span_the_horizon", {"mutation": ROW_LABEL})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "violated run: exit 1" in r.stdout


def test_check_on_a_hand_built_frame_is_rejected(repo):
    # Prevents: a check proven only on a frame the producer cannot emit.
    r = violate(repo, "test_check_on_a_hand_built_frame", {"mutation": ROW_LABEL})
    assert r.returncode == 1
    assert "producer observations.py never executed" in r.stderr


def test_check_repeating_the_producers_assignment_is_rejected(repo):
    # Prevents: a check that compares a value with one derived from the same source.
    bar = {"mutation": {"file": "observations.py", "old": "BAR = 1\n", "new": "BAR = 2\n"}}
    r = violate(repo, "test_bar_closes_one_bar_after_it_opens", bar)
    assert r.returncode == 1
    assert "passes on the violated variant" in r.stderr


def test_mutation_in_code_the_test_never_runs_is_rejected(repo):
    dead = {
        "mutation": {"file": "observations.py", "old": "    return 0\n", "new": "    return 1\n"}
    }
    r = violate(repo, "test_labels_span_the_horizon", dead)
    assert r.returncode == 1
    assert "mutated lines of observations.py never executed" in r.stderr


def test_mutation_that_breaks_the_import_is_rejected(repo):
    broken = {"mutation": {"file": "observations.py", "old": "BAR = 1\n", "new": "BAR = = 1\n"}}
    r = violate(repo, "test_labels_span_the_horizon", broken)
    assert r.returncode == 1
    assert "not a test failure" in r.stderr


def test_perturbed_producer_output_is_accepted(repo):
    r = violate(repo, "test_gap_check_on_perturbed_bars", {"perturbation": "drop_window"})
    assert r.returncode == 0, r.stdout + r.stderr


def test_perturbation_the_test_never_applies_is_rejected(repo):
    r = violate(repo, "test_gap_check_that_never_perturbs", {"perturbation": "drop_window"})
    assert r.returncode == 1
    assert "perturbation drop_window was never called" in r.stderr
    assert "passes on the violated variant" in r.stderr


def test_ambiguous_mutation_is_refused_before_anything_runs(repo):
    # Atomicity: an invalid declaration edits no file and runs no test.
    twice = {"mutation": {"file": "observations.py", "old": "t", "new": "u"}}
    before = (repo / "observations.py").stat().st_mtime_ns
    r = violate(repo, "test_labels_span_the_horizon", twice)
    assert r.returncode == 1
    assert "need exactly 1" in r.stderr
    assert "correct run" not in r.stdout
    assert (repo / "observations.py").stat().st_mtime_ns == before


def test_violated_input_built_by_hand_is_rejected(repo):
    # Prevents: a test that runs the producer for its passing half and hands the check a built
    # frame for its failing half.
    r = violate(repo, "test_gap_check_swapping_in_a_built_frame", {"perturbation": "drop_window"})
    assert r.returncode == 1
    assert "violated run: producer observations.py never executed" in r.stderr


def test_producer_run_in_a_child_process_is_traced(repo):
    # Prevents: rejecting a sound test because the producer runs in a stage subprocess, as
    # R2P's run.py starts every stage; the trace saw only the pytest process.
    r = violate(repo, "test_labels_from_the_stage_script", {"mutation": ROW_LABEL}, "labels.py")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "violated run: exit 1" in r.stdout


def test_child_started_with_its_own_environment_is_traced(repo):
    # Prevents: the same rejection when the test starts the stage with an explicit env that
    # drops PYTHONPATH, as R2P's tests/cases helpers do.
    r = violate(
        repo,
        "test_labels_from_the_stage_script_in_a_clean_environment",
        {"mutation": ROW_LABEL},
        "labels.py",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "violated run: exit 1" in r.stdout


def bars(repo, name, hours):
    path = repo / name
    path.write_text(json.dumps([[t, 100.0 + t] for t in hours if not 20 <= t < 23]))
    return str(path)


FILE_TEST = "test_labels_span_the_horizon_on_the_bars_file"


def test_a_reduction_without_the_gap_falls_back_to_the_larger_fixture(repo):
    # Prevents: accepting a test on a reduced fixture that no longer holds the rows the
    # violation needs, where the violated variant passes for want of a gap.
    fixtures = [
        {"name": "no-gap", "files": {"bars.json": bars(repo, "small.json", range(15))}},
        {"name": "committed", "files": {}},
    ]
    r = violate(repo, FILE_TEST, {"mutation": ROW_LABEL}, fixtures=fixtures)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "fixture no-gap: rejected: the test passes on the violated variant" in r.stdout
    assert "fixture (both runs): committed" in r.stdout
    assert (repo / "bars.json").read_text() == BARS


def test_a_reduction_that_keeps_the_gap_is_accepted(repo):
    fixtures = [
        {"name": "gap-window", "files": {"bars.json": bars(repo, "w.json", range(15, 31))}},
        {"name": "committed", "files": {}},
    ]
    r = violate(repo, FILE_TEST, {"mutation": ROW_LABEL}, fixtures=fixtures)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "fixture (both runs): gap-window" in r.stdout
    assert (repo / "bars.json").read_text() == BARS


def test_every_fixture_rejected_is_a_rejection(repo):
    fixtures = [{"name": "no-gap", "files": {"bars.json": bars(repo, "s.json", range(15))}}]
    r = violate(repo, FILE_TEST, {"mutation": ROW_LABEL}, fixtures=fixtures)
    assert r.returncode == 1
    assert "no fixture satisfies both runs" in r.stderr


def test_an_oversized_reduced_fixture_is_refused_before_anything_runs(repo):
    big = repo / "big.json"
    big.write_text(" " * (10 * 1024 * 1024 + 1))
    fixtures = [
        {"name": "big", "files": {"bars.json": str(big)}},
        {"name": "committed", "files": {}},
    ]
    r = violate(repo, FILE_TEST, {"mutation": ROW_LABEL}, fixtures=fixtures)
    assert r.returncode == 1
    assert "fixture big: big.json is over 10 MB" in r.stderr
    assert "correct run" not in r.stdout
    assert (repo / "bars.json").read_text() == BARS


def test_a_relative_root_is_resolved_from_the_declaration(repo, tmp_path_factory):
    # Prevents: a declaration committed in a repository working only from one directory.
    unit = repo / ".workspace" / "work" / "u1"
    unit.mkdir(parents=True)
    decl = {
        "test": "test_pipeline.py::test_labels_span_the_horizon",
        "root": "../../..",
        "command": [sys.executable, "-m", "pytest", "-q"],
        "producer": "observations.py",
        "variant": {"mutation": ROW_LABEL},
        "fixture": "RAW in test_pipeline.py",
    }
    (unit / "horizon.json").write_text(json.dumps(decl))
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    env = {**os.environ, "PYTHONPATH": str(repo)}
    r = subprocess.run(
        [sys.executable, BIN, "violate", str(unit / "horizon.json")],
        capture_output=True,
        text=True,
        env=env,
        cwd=elsewhere,
    )
    assert r.returncode == 0, r.stdout + r.stderr


ROWS = """\
def rows(paths, upper=False):
    out, failed = [], False
    for p in paths:
        if p.startswith("missing"):
            failed = True
            continue
        out.append(p)
        if upper:
            out.append(p.upper())
    if failed:
        return []
    return out


def count(paths):
    n = 0
    for p in paths:
        n += 1
    return n
"""

ROWS_TEST = """\
from rows import rows


def test_a_missing_path_yields_no_rows():
    assert rows(["a", "missing-b"]) == []
"""


def violate_rows(tmp_path, old):
    (tmp_path / "rows.py").write_text(ROWS)
    (tmp_path / "test_rows.py").write_text(ROWS_TEST)
    decl = {
        "test": "test_rows.py::test_a_missing_path_yields_no_rows",
        "root": str(tmp_path),
        "command": [sys.executable, "-m", "pytest", "-q"],
        "producer": "rows.py",
        "variant": {"mutation": {"file": "rows.py", "old": old, "new": ""}},
        "fixture": "the paths in test_rows.py",
    }
    (tmp_path / "violation.json").write_text(json.dumps(decl))
    return subprocess.run(
        [sys.executable, BIN, "violate", str(tmp_path / "violation.json")],
        capture_output=True,
        text=True,
    )


def test_deletion_after_a_branch_the_test_skips_is_accepted(tmp_path):
    # Prevents: rejecting a deletion the test reaches because the line before it is the body of
    # an `if` the test does not enter, as when a later change added `if upper:` above the
    # deleted guard in the workflow 1.9.0 trial.
    r = violate_rows(tmp_path, "    if failed:\n        return []\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "violated run: exit 1" in r.stdout
    assert (tmp_path / "rows.py").read_text() == ROWS


def test_deletion_of_code_the_test_never_reaches_is_rejected(tmp_path):
    # Prevents: accepting a deletion from code the test never runs, which no test failure can
    # be attributed to.
    r = violate_rows(tmp_path, "    n = 0\n")
    assert r.returncode == 1
    assert "lines the mutation deletes from rows.py never executed" in r.stderr


def test_producer_run_in_a_child_without_site_is_traced(repo):
    # Prevents: rejecting a sound test whose stage runs as `python -S`, as a stdlib-only check
    # does: without `site` the interpreter never loads the tracer, so the producer looked unrun.
    r = violate(
        repo, "test_labels_from_the_stage_script_without_site", {"mutation": ROW_LABEL}, "labels.py"
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "violated run: exit 1" in r.stdout


PROBE = """\
import json
import sys

def report():
    print(json.dumps({
        "path": sys.path, "argv": sys.argv, "name": __name__, "file": globals().get("__file__"),
        "site": "site" in sys.modules, "flags": [sys.flags.no_site, sys.flags.isolated,
        sys.flags.ignore_environment],
    }))

report()
"""

CHILDREN = """\
import json
import subprocess
import sys

CODE = open("probe.py").read()
out = []
for opts in (["-S", "-m", "probe", "a"], ["-I", "probe.py", "a"], ["-Ec", CODE, "a"]):
    run = subprocess.run([sys.executable, *opts], capture_output=True, text=True)
    out.append([run.returncode, run.stdout, run.stderr])
print(json.dumps(out))
"""


def test_isolated_child_runs_as_it_would_untraced(tmp_path):
    # Prevents: a child that the trace restarts to get around -S, -I or -E running differently
    # from how it runs untraced (another sys.path, argv or __main__, or `site` loaded), so the
    # test checks something other than what it checks outside `verification violate`; and the
    # same child left untraced.
    (tmp_path / "probe.py").write_text(PROBE)
    (tmp_path / "children.py").write_text(CHILDREN)
    trace_dir = tmp_path / "trace"
    trace_dir.mkdir()
    env = {**os.environ, "PYTHONPATH": TRACE_DIR, "VERIFICATION_TRACE_DIR": str(trace_dir)}

    def children(env):
        run = subprocess.run(
            [sys.executable, "children.py"], cwd=tmp_path, env=env, capture_output=True, text=True
        )
        assert run.returncode == 0, run.stderr
        return json.loads(run.stdout)

    traced = children(env)
    untraced = children({k: v for k, v in env.items() if k != "VERIFICATION_TRACE_DIR"})
    assert [c[0] for c in untraced] == [0, 0, 0], untraced
    assert traced == untraced
    ran = set()
    for path in trace_dir.glob("*.json"):
        ran |= {
            (os.path.basename(f), name) for f, name in json.loads(path.read_text())["functions"]
        }
    assert ("probe.py", "report") in ran
    assert ("<string>", "report") in ran


def test_child_ignoring_the_environment_is_not_run_from_stale_bytecode(repo):
    # Prevents: a `python -E` (or -I) child ignoring PYTHONPYCACHEPREFIX, violate's fresh
    # bytecode cache, and importing the unmutated producer from __pycache__, so the test passes
    # on the mutation. An unchecked-hash .pyc of the original stands in for a timestamp .pyc
    # that a same-size mutation, written in the same second, would match.
    source = str(repo / "labels.py")
    py_compile.compile(
        source,
        cfile=importlib.util.cache_from_source(source),
        doraise=True,
        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
    )
    r = violate(
        repo,
        "test_labels_from_the_stage_script_ignoring_the_environment",
        {"mutation": ROW_LABEL},
        "labels.py",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "violated run: exit 1" in r.stdout


SOURCES = (
    "id,date_read,primary_source\r\n"
    "a,2026-11-02,https://arxiv.org/abs/2401.00001\r\n"
    "b,2026-11-03,https://github.com/org/b\r\n"
)

TABLE_TEST = """\
import csv
from pathlib import Path


def read(path):
    with Path(path).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_every_row_names_its_source():
    rows = read("tables/sources.csv")
    assert rows and all(row["primary_source"] for row in rows)


def test_every_row_of_the_copy_names_its_source():
    rows = read("tables/copy.csv")
    assert rows and all(row["primary_source"] for row in rows)
"""

TABLE_AT_IMPORT_TEST = """\
import csv
import datetime

with open("tables/sources.csv", newline="", encoding="utf-8") as fh:
    DATES = [datetime.date.fromisoformat(r["date_read"]) for r in csv.DictReader(fh)]


def test_dates_are_in_the_past():
    assert all(d <= datetime.date.today() for d in DATES)
"""

EMPTY_SOURCE = {
    "file": "tables/sources.csv",
    "old": ",https://github.com/org/b\r\n",
    "new": ",\r\n",
}


def violate_table(tmp_path, test, edit=EMPTY_SOURCE, test_file="test_tables.py"):
    """A repository holding a hand-written table and its tests; no code produces the table."""
    (tmp_path / "tables").mkdir(exist_ok=True)
    (tmp_path / "tables" / "sources.csv").write_bytes(SOURCES.encode())
    (tmp_path / "tables" / "copy.csv").write_bytes(SOURCES.encode())
    (tmp_path / "test_tables.py").write_text(TABLE_TEST)
    (tmp_path / "test_tables_at_import.py").write_text(TABLE_AT_IMPORT_TEST)
    decl = {
        "test": f"{test_file}::{test}",
        "root": str(tmp_path),
        "command": [sys.executable, "-m", "pytest", "-q"],
        "variant": {"data_edit": edit},
        "fixture": "tables/sources.csv as committed",
    }
    (tmp_path / "violation.json").write_text(json.dumps(decl))
    return subprocess.run(
        [sys.executable, BIN, "violate", str(tmp_path / "violation.json")],
        capture_output=True,
        text=True,
    )


def test_data_edit_rejected_by_table_test_is_accepted(tmp_path):
    # Prevents: a test of a hand-written table, which no code produces, being refused for want
    # of a producer, so its coverage row can only be waived.
    r = violate_table(tmp_path, "test_every_row_names_its_source")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "correct run: exit 0" in r.stdout
    assert "violated run: exit 1" in r.stdout


def test_data_edit_on_a_file_the_test_never_reads_is_rejected(tmp_path):
    # Prevents: accepting a test that checks another copy of the table, or none, whose failure
    # cannot come from the edit.
    r = violate_table(tmp_path, "test_every_row_of_the_copy_names_its_source")
    assert r.returncode == 1
    assert "never opened tables/sources.csv" in r.stderr


def test_data_edit_restores_the_file(tmp_path):
    # Prevents: the committed table left edited, or with its line endings rewritten, after a
    # run, including one whose violated run crashes at collection instead of failing a test.
    r = violate_table(tmp_path, "test_every_row_names_its_source")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "tables" / "sources.csv").read_bytes() == SOURCES.encode()

    bad_date = {"file": "tables/sources.csv", "old": "2026-11-03", "new": "2026-13-03"}
    r = violate_table(
        tmp_path, "test_dates_are_in_the_past", bad_date, test_file="test_tables_at_import.py"
    )
    assert r.returncode == 1
    assert "not a test failure" in r.stderr
    assert (tmp_path / "tables" / "sources.csv").read_bytes() == SOURCES.encode()


def test_data_edit_text_must_occur_once_before_anything_runs(tmp_path):
    twice = {"file": "tables/sources.csv", "old": "2026-11-0", "new": "2027-11-0"}
    r = violate_table(tmp_path, "test_every_row_names_its_source", twice)
    assert r.returncode == 1
    assert "need exactly 1" in r.stderr
    assert "correct run" not in r.stdout


NATIVE_READERS = {
    "polars.read_csv": ("polars", "polars.read_csv(path)"),
    "polars.scan_csv": ("polars", "polars.scan_csv(path).collect()"),
    "pyarrow.csv.read_csv": ("pyarrow.csv", "polars.from_arrow(pyarrow.csv.read_csv(path))"),
}

NATIVE_TABLE_TEST = """\
import {module}

import polars


def test_every_row_names_its_source():
    path = "tables/sources.csv"
    rows = {read}
    sources = rows["primary_source"].cast(polars.String).fill_null("")
    assert rows.height and (sources != "").all()
"""


@pytest.mark.parametrize("reader", NATIVE_READERS)
def test_data_edit_read_by_a_native_reader_is_accepted(tmp_path, reader):
    # Prevents: a table test that reads its table with Polars or pyarrow, which open the file
    # in native code and raise no `open` audit event, being rejected as never opening it.
    module, read = NATIVE_READERS[reader]
    pytest.importorskip("polars")
    pytest.importorskip(module)
    (tmp_path / "test_native.py").write_text(NATIVE_TABLE_TEST.format(module=module, read=read))
    r = violate_table(tmp_path, "test_every_row_names_its_source", test_file="test_native.py")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "violated run: exit 1" in r.stdout
    assert (tmp_path / "tables" / "sources.csv").read_bytes() == SOURCES.encode()


def test_data_edit_restores_access_and_modification_times(tmp_path):
    # Prevents: the committed table left with the access time 0 that violate sets to see a
    # native read, or with the modification time of the edited copy.
    violate_table(tmp_path, "test_every_row_names_its_source")
    table = tmp_path / "tables" / "sources.csv"
    os.utime(table, ns=(1_700_000_000_000_000_000, 1_600_000_000_000_000_000))
    decl = tmp_path / "violation.json"
    r = subprocess.run([sys.executable, BIN, "violate", str(decl)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    st = table.stat()
    assert (st.st_atime_ns, st.st_mtime_ns) == (
        1_700_000_000_000_000_000,
        1_600_000_000_000_000_000,
    )


NOATIME = """\
set -e
mount -t tmpfs -o noatime none "$1"
cp -a "$2/." "$1/"
python3 - "$1/violation.json" "$2" "$1" <<'PY'
import json, sys
path, old, new = sys.argv[1:]
decl = json.load(open(path))
decl["root"] = new
json.dump(decl, open(path, "w"))
PY
exec "$3" "$4" violate "$1/violation.json"
"""


def test_data_edit_without_access_times_cannot_tell_rather_than_never_opened(tmp_path):
    # Prevents: a test whose native reader did open the table being reported as never opening
    # it on a noatime filesystem, where the access time cannot move.
    if subprocess.run(["unshare", "-rm", "true"], capture_output=True).returncode != 0:
        pytest.skip("needs unprivileged mount namespaces (unshare -rm) for a noatime mount")
    repo, mnt = tmp_path / "repo", tmp_path / "mnt"
    repo.mkdir()
    mnt.mkdir()
    violate_table(repo, "test_every_row_of_the_copy_names_its_source")
    r = subprocess.run(
        ["unshare", "-rm", "sh", "-c", NOATIME, "sh", str(mnt), str(repo), sys.executable, BIN],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 1, r.stdout + r.stderr
    assert "cannot tell whether the test opened tables/sources.csv" in r.stderr
    assert "never opened" not in r.stderr
