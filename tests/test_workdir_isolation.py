"""Tests for per-test dedicated workdir isolation in TestRunner.

Many BDF modules write fixed-name scratch files into the process cwd, so
concurrent tests sharing check_dir overwrite each other's files (test060
nrcc crash, amdcluster 2026-12-19). Every test must now run in its own
`<name>_ws` workdir with the stage inputs copied in.
"""
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import logging

from src.test_runner import TestRunner
from src.models import TestCase

LOGGER = logging.getLogger("t.workdir")


def _make_runner(tmp_path: Path) -> TestRunner:
    config = {
        "build": {"source_dir": str(tmp_path / "pkg"), "build_dir": "build"},
        "tests": {"env": {}},
    }
    return TestRunner(config, logger=LOGGER)


def _make_case(tmp_path: Path, with_restart: bool = False) -> TestCase:
    inp = tmp_path / "test001.inp"
    inp.write_text("%COMPASS\nEND\n")
    case = TestCase(
        name="test001",
        input_file=inp,
        log_file=tmp_path / "pkg" / "build" / "check" / "test001.log",
        reference_file=tmp_path / "test001.check",
        command=["bdfdrv.py", "-r", "test001.inp"],
    )
    if with_restart:
        res = tmp_path / "test001.res.inp"
        res.write_text("%COMPASS RESTART\nEND\n")
        case.restart_input = res
    return case


def test_single_stage_runs_in_dedicated_workdir(tmp_path):
    runner = _make_runner(tmp_path)
    case = _make_case(tmp_path)
    env = {}
    workdir = runner._prepare_workdir(case, env)

    assert workdir == runner.check_dir / "test001_ws"
    assert workdir.is_dir()
    assert env["BDF_WORKDIR"] == str(workdir)
    # Stage input is copied into the workdir (bdfdrv resolves it vs cwd).
    assert (workdir / "test001.inp").read_text().startswith("%COMPASS")
    # The streamed stdout log is exposed inside the workdir (plotspec reads
    # "$BDFTASK.log" from its cwd).
    assert (workdir / "test001.log").is_symlink()
    # Restart input is NOT copied for single-stage cases.
    assert not (workdir / "test001.res.inp").exists()


def test_restart_stage_inputs_both_copied(tmp_path):
    runner = _make_runner(tmp_path)
    case = _make_case(tmp_path, with_restart=True)
    env = {}
    workdir = runner._prepare_workdir(case, env)

    assert (workdir / "test001.inp").exists()
    assert (workdir / "test001.res.inp").exists()
    assert env["BDF_WORKDIR"] == str(workdir)


def test_stale_workdir_is_recreated_clean(tmp_path):
    runner = _make_runner(tmp_path)
    case = _make_case(tmp_path)

    leftover = runner.check_dir / "test001_ws"
    leftover.mkdir(parents=True)
    (leftover / "CCLVEC.DAT").write_text("foreign solver state")

    workdir = runner._prepare_workdir(case, {})
    assert workdir == leftover
    assert not (workdir / "CCLVEC.DAT").exists()  # wiped before rerun
