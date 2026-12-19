"""
Test runner: discover test inputs, execute commands, and compare results
"""

import logging
import os
import random
import shlex
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, Any, List, Optional

from .models import TestCase, TestResult, CommandResult, ComparisonResult
from .result_comparator import ResultComparator
from .utils import resolve_source_path, wildcard_to_name, resolve_source_dir, raise_stack_limit

# Lazy import solvent_parser to avoid hard dependency
_has_solvent = None
_extract_solvent = None


def _solvent_init():
    global _has_solvent, _extract_solvent
    if _has_solvent is None:
        try:
            from .solvent_parser import has_solvent as hs, extract_solvent_from_input as esi
            _has_solvent = hs
            _extract_solvent = esi
        except ImportError:
            _has_solvent = lambda _: False
            _extract_solvent = lambda _: None
_solvent_init()


class TestRunner:
    """Execute tests defined by input/reference patterns"""

    def __init__(self, config: Dict[str, Any], logger: Optional[logging.Logger] = None):
        self.config = config
        self.build_cfg = config.get("build", {})
        self.tests_cfg = config.get("tests", {})
        self.source_dir = resolve_source_dir(config)
        # build/check directory inside the build tree for all test artefacts
        self.build_dir = self.source_dir / self.build_cfg.get("build_dir", "build")
        # Installed package root for BDFHOME
        self.bdf_home = self.build_dir / "bdf-pkg-full"
        self.check_dir = self.build_dir / "check"
        self.check_dir.mkdir(parents=True, exist_ok=True)

        # Environment configuration (including a single scratch directory)
        self.env_cfg = self.tests_cfg.get("env", {})
        tmp_template = str(self.env_cfg.get("BDF_TMPDIR", "/tmp/$RANDOM"))
        rnd = random.randint(0, 999999)
        self.tmp_dir = Path(tmp_template.replace("$RANDOM", str(rnd)))
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

        self.test_dir = self.tests_cfg.get("test_dir", "tests/input")
        self.reference_dir = self.tests_cfg.get("reference_dir", "tests/check")
        self.input_pattern = self.tests_cfg.get("input_pattern", "test*.inp")
        # Reference and check file patterns (both *.check)
        self.reference_pattern = self.tests_cfg.get("reference_pattern", "test*.check")
        self.check_pattern = self.tests_cfg.get("check_pattern", "test*.check")
        self.log_pattern = self.tests_cfg.get("log_file_pattern", "test*.log")
        self.test_command_template = self.tests_cfg.get("test_command", "{BDFHOME}/sbin/bdf.drv")
        self.test_args_template = self.tests_cfg.get("test_args_template", "-r {input_file}")
        self.test_args_template_list = shlex.split(self.test_args_template)
        self.result_pattern = self.tests_cfg.get("result_extraction", {}).get("pattern", "DATACHECK")
        # Optional named test profiles (smoke/core/full) and enabled range
        self.profiles_cfg = self.tests_cfg.get("profiles", {})
        self.current_profile = self.tests_cfg.get("profile")
        tolerance = self.tests_cfg.get("tolerance", 0.0)
        mode = self.tests_cfg.get("tolerance_mode", "strict")
        scale_cfg = self.tests_cfg.get("tolerance_scale", {})
        scale_map = {
            "strict": float(scale_cfg.get("strict", 1.0)),
            "loose": float(scale_cfg.get("loose", 5.0)),
        }
        self.comparator = ResultComparator(tolerance=tolerance, mode=mode, scale_map=scale_map)
        self.timeout = self.tests_cfg.get("timeout", 3600)
        # Max number of tests to run in parallel (1 = sequential)
        self.max_parallel = int(self.tests_cfg.get("max_parallel", 1) or 1)

        # Derive a sensible default for OMP_NUM_THREADS if not set in config:
        # use (num_cores / max_parallel), at least 1.
        cores = os.cpu_count() or 1
        if "OMP_NUM_THREADS" not in self.env_cfg:
            per_test_threads = max(1, cores // max(self.max_parallel, 1))
            self.env_cfg["OMP_NUM_THREADS"] = per_test_threads
        self.logger = logger or logging.getLogger("bdf_autotest.tests")

        # When BDF is built with HDF5, its Python helpers (bdfhdf5.py,
        # bdfh5_manifest.py) import h5py at runtime. Surface a missing h5py
        # before tests start instead of letting every checkpoint-touching test
        # fail with a cryptic ModuleNotFoundError.
        from .build_manager import resolve_hdf5
        self.hdf5 = resolve_hdf5(self.config)
        self._warn_if_h5py_missing()

        # BDF tests need a large stack (`ulimit -s unlimited` on Linux).
        # Subprocesses inherit this, so raising once here covers every test.
        raise_stack_limit(self.logger)

    def _warn_if_h5py_missing(self) -> None:
        if not self.hdf5.enabled:
            return
        try:
            import h5py  # noqa: F401
        except ImportError:
            self.logger.error(
                "BDF is built with HDF5 support, but the Python 'h5py' package "
                "is not importable in this environment. Tests that touch HDF5 "
                "checkpoints will fail with ModuleNotFoundError. "
                "Install it with: pip install h5py"
            )

    def _build_test_env(self, case: TestCase) -> Dict[str, str]:
        """Assemble the environment for one test run."""
        env = os.environ.copy()
        # BDFHOME: installed package directory
        env["BDFHOME"] = str(self.bdf_home)
        # BDF_TMPDIR: per-test scratch directory under the global tmp_dir
        case_tmp_dir = self.tmp_dir / case.name
        case_tmp_dir.mkdir(parents=True, exist_ok=True)
        env["BDF_TMPDIR"] = str(case_tmp_dir)
        # BDF built with HDF5 uses the .bdfh5 checkpoint as the primary chkfil
        # when this flag is set. Inject it for HDF5-enabled builds; an explicit
        # value in tests.env below still wins, so users can override it.
        if self.hdf5.enabled:
            env["BDF_H5_CHKFIL_PRIMARY"] = "1"
        # OpenMP settings with defaults
        env["OMP_NUM_THREADS"] = str(self.env_cfg.get("OMP_NUM_THREADS", 8))
        env["OMP_STACKSIZE"] = str(self.env_cfg.get("OMP_STACKSIZE", "512M"))
        # Any additional env keys from config.env
        for key, value in self.env_cfg.items():
            if key not in {"BDF_TMPDIR", "OMP_NUM_THREADS", "OMP_STACKSIZE"}:
                env[str(key)] = str(value)
        return env

    def discover_tests(self) -> List[TestCase]:
        """Find all tests matching the glob pattern"""
        test_path = resolve_source_path(self.source_dir, self.test_dir)
        reference_path = resolve_source_path(self.source_dir, self.reference_dir)
        # input_pattern may be a comma-separated list of glob patterns
        # (e.g. "test*.inp,mp2_gradient*.inp"); results are merged and sorted.
        patterns = [pt.strip() for pt in self.input_pattern.split(",") if pt.strip()]
        seen = set()
        input_files = []
        for pt in patterns:
            for f in test_path.glob(pt):
                if f not in seen:
                    seen.add(f)
                    input_files.append(f)
        input_files = sorted(input_files)
        cases = []

        # Optional numeric range filter for enabled tests (e.g. 1-20)
        range_cfg = self.tests_cfg.get("enabled_range", {})
        min_id = range_cfg.get("min")
        max_id = range_cfg.get("max")

        # If a named profile is selected, override min/max with profile settings
        if self.current_profile and isinstance(self.profiles_cfg, dict):
            prof = self.profiles_cfg.get(self.current_profile)
            if prof:
                prof_min = prof.get("min")
                prof_max = prof.get("max")
                if prof_min is not None:
                    min_id = prof_min
                if prof_max is not None:
                    max_id = prof_max

        for input_file in input_files:
            name = input_file.stem
            if name.endswith(".res"):
                # Restart continuation stage of a two-stage test; it is
                # executed as part of its parent case (testXXX), never alone.
                self.logger.debug("Skipping standalone restart stage %s", input_file.name)
                continue

            # Apply enabled_range filter if configured
            if name.startswith("test") and (min_id is not None or max_id is not None):
                try:
                    idx = int(name[4:])
                except ValueError:
                    idx = None
                if idx is not None:
                    if min_id is not None and idx < min_id:
                        continue
                    if max_id is not None and idx > max_id:
                        continue

            # Copy the main input file and any support files with the same stem
            # into the build/check directory. This ensures tests that require
            # extra files (e.g. test075.inp + test075.extcharge) work correctly.
            check_input = self.check_dir / input_file.name
            shutil.copy2(input_file, check_input)
            try:
                for support in input_file.parent.glob(f"{name}.*"):
                    if support.name == input_file.name:
                        continue
                    shutil.copy2(support, self.check_dir / support.name)
            except Exception:
                # Non‑fatal; missing support files will show up as regular test failures
                self.logger.debug("Failed to copy some support files for %s", name)

            # Two-stage restart test: a sibling `<name>.res.inp` turns this
            # case into a stop->continue chain (see TestCase.restart_input).
            restart_input = None
            res_file = input_file.parent / f"{name}.res.inp"
            if res_file.exists():
                shutil.copy2(res_file, self.check_dir / res_file.name)
                restart_input = self.check_dir / res_file.name
                self.logger.info("Test %s is a two-stage restart case (%s)", name, res_file.name)

            log_name = wildcard_to_name(self.log_pattern, name)
            log_file = self.check_dir / log_name

            # Reference file is tests/check/testXXX.check
            reference_file = reference_path / f"{name}.check"

            # Extract solvent info from the input file (only when solvent keywords are present)
            solvent_info = None
            try:
                input_text = input_file.read_text(encoding="utf-8", errors="replace")
                if _has_solvent(input_text):
                    solvent_info = _extract_solvent(input_text)
            except Exception:
                pass  # Non-fatal

            command = self._build_command(check_input.name)
            cases.append(
                TestCase(
                    name=name,
                    input_file=check_input,
                    log_file=log_file,
                    reference_file=reference_file,
                    command=command,
                    solvent_info=solvent_info,
                    restart_input=restart_input,
                )
            )

        self.logger.info("Discovered %s test(s)", len(cases))
        return cases

    def _build_command(self, input_name: str) -> List[str]:
        command_str = self.test_command_template.replace("{BDFHOME}", str(self.bdf_home))
        command = shlex.split(command_str)
        args = [arg.format(input_file=input_name) for arg in self.test_args_template_list]
        command.extend(args)
        return command

    def run_all(self) -> List[TestResult]:
        """Run all discovered tests (optionally in parallel)."""
        results: List[TestResult] = []
        cases = self.discover_tests()
        try:
            if not cases:
                return []

            if self.max_parallel <= 1:
                # Sequential execution (default, preserves previous behavior)
                for case in cases:
                    result = self._run_test_case(case)
                    results.append(result)
            else:
                # Parallel execution with ThreadPoolExecutor
                self.logger.info("Running tests in parallel with max_parallel=%s", self.max_parallel)
                with ThreadPoolExecutor(max_workers=self.max_parallel) as executor:
                    future_to_case = {executor.submit(self._run_test_case, case): case for case in cases}
                    for future in as_completed(future_to_case):
                        case = future_to_case[future]
                        try:
                            result = future.result()
                        except Exception as exc:  # noqa: BLE001
                            self.logger.error("Test %s raised an exception: %s", case.name, exc)
                            # Create a failure result stub if something unexpected happens
                            duration = 0.0
                            result = TestResult(
                                success=False,
                                command=case.command,
                                cwd=str(self.source_dir),
                                exit_code=1,
                                stdout="",
                                stderr=str(exc),
                                duration=duration,
                                test_case=case,
                            )
                        results.append(result)
        finally:
            # Clean up scratch directory after all tests
            try:
                if self.tmp_dir.exists():
                    shutil.rmtree(self.tmp_dir)
            except Exception:
                # Do not fail the whole run if cleanup fails
                self.logger.warning("Failed to remove scratch directory %s", self.tmp_dir)
        return results

    def _prepare_workdir(self, case: TestCase, env: Dict[str, str]) -> Path:
        """Give every test a dedicated workdir and point BDF_WORKDIR at it.

        Many BDF modules write FIXED-NAME files into the process cwd: the
        CC/nrcc solver family (CCLVEC.DAT, CCRVEC.DAT, HDIAG.DAT, VECIN.DAT,
        VECOUT.DAT, W?MBEJ.tmp, IABCI*.tmp, SABCDAB.tmp, WEFAM*.tmp,
        bdfintegrals.data), BDFFRAG (fragment*, *.densdata), DL-FIND
        (dlf_*.chk), SecScf (SecScf-unknown.ScratchFile) and fort.* units.
        Sharing check_dir across concurrently running tests let them read or
        overwrite each other's files mid-run: the amdcluster 2026-12-19 full
        batch (max_parallel=4) killed test060's nrcc Davidson iterations with
        exit 100 and a truncated 47/78-line CHECKDATA extract, while the same
        test passes 78/78 in a clean solo workdir. Restart (two-stage) tests
        were already isolated for the same reason (.bdfgeoopt_restart.h5);
        now every test is.
        """
        workdir = self.check_dir / f"{case.name}_ws"
        if workdir.exists():
            shutil.rmtree(workdir)
        workdir.mkdir(parents=True)
        env["BDF_WORKDIR"] = str(workdir)
        # bdfdrv resolves the input name relative to cwd, so the stage inputs
        # must be present inside the dedicated workdir.
        shutil.copy2(case.input_file, workdir / case.input_file.name)
        if case.restart_input is not None:
            shutil.copy2(case.restart_input, workdir / case.restart_input.name)
        # plotspec-style "% $BDFHOME/sbin/plotspec.py ... $BDFTASK" helpers run
        # with cwd = this workdir and read the streamed stdout log as
        # "$BDFTASK.log". The canonical log lives at check_dir/<name>.log for
        # CHECKDATA extraction and archiving; expose it inside the workdir via
        # a symlink (observed: test119/test149 plotspec stages aborted with
        # "cannot open the BDF output file!" when the log was only in
        # check_dir, amdcluster 2026-12-19 rerun).
        try:
            (workdir / case.log_file.name).symlink_to(case.log_file.resolve())
        except OSError:
            pass
        return workdir

    def _run_test_case(self, case: TestCase) -> TestResult:
        self.logger.info("Running test %s", case.name)
        case.log_file.parent.mkdir(parents=True, exist_ok=True)
        start_time = time.monotonic()

        # Prepare environment variables
        env = self._build_test_env(case)

        # Remove stale outputs from previous runs of this test (chkfil/bdfh5/
        # optgeom restart files etc.). BDF picks these up across tasks (the
        # $compass `check` keyword, BDFOPT restart), so a leftover from an
        # earlier run silently continues an old optimization instead of
        # starting fresh and corrupts reproducibility (observed on test136/
        # test156/test161, 2026-11-07).
        for stale in self.check_dir.glob(f"{case.name}.*"):
            if stale.suffix in {".inp", ".check"}:
                continue
            try:
                stale.unlink()
            except OSError:
                pass

        workdir = self._prepare_workdir(case, env)

        # Run BDF so that its stdout/stderr are written directly to the per-test
        # log file in the working directory.
        #
        # NOTE:
        # - Some BDF inputs (e.g. test149) execute shell commands like
        #   "% $BDFHOME/sbin/plotspec.py ... $BDFTASK" which expect the BDF
        #   output file to exist on disk as "$BDFTASK.out" or "$BDFTASK.log".
        # - If we captured stdout/stderr in memory instead of a real file,
        #   these helper scripts would fail with "cannot open the BDF output file".
        # - By streaming output directly into "testXXX.log" under the check
        #   directory, the file exists during the run and tools like
        #   "plotspec.py" can read it successfully.
        def _run_stage(command, log_path, timeout):
            with open(log_path, "w", encoding="utf-8") as log_f:
                proc = subprocess.run(
                    command,
                    cwd=workdir,
                    env=env,
                    stdout=log_f,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                    check=False,
                    text=True,
                )
            return proc.returncode

        case.log_file.parent.mkdir(parents=True, exist_ok=True)
        exit_code = _run_stage(case.command, case.log_file, self.timeout)

        # Restart continuation stage: the stop stage is EXPECTED to exit
        # non-zero (e.g. OPT_NOT_CONVERGED, exit 100); the chain verdict is
        # decided by the restart stage only.
        if case.restart_input is not None:
            res_command = self._build_command(case.restart_input.name)
            res_log = self.check_dir / f"{case.name}.res{case.log_file.suffix}"
            exit_code = _run_stage(res_command, res_log, self.timeout)
            case.log_file = res_log       # CHECKDATA is extracted from the restart stage
            case.command = res_command

        duration = time.monotonic() - start_time

        # We already streamed all output to the log file, which downstream
        # components (error parser, LLM analyzer, report generator) read
        # directly. To keep memory usage reasonable for long runs, we do not
        # duplicate the full log contents into stdout/stderr here.
        test_result = TestResult(
            success=exit_code == 0,
            command=case.command,
            cwd=str(self.source_dir),
            exit_code=exit_code,
            stdout="",
            stderr="",
            duration=duration,
            test_case=case,
        )

        check_file = self._extract_check_file(case)
        # Use specialized CHECKDATA comparison with per-key tolerances
        comparator_result = self.comparator.compare_check_files(check_file, case.reference_file)
        test_result.comparison = comparator_result
        test_result.success = test_result.success and comparator_result.matched

        if test_result.success:
            self.logger.info("Test %s passed", case.name)
        else:
            self.logger.error("Test %s failed", case.name)
            # Log exit code
            if test_result.exit_code != 0:
                self.logger.error("  Exit code: %s", test_result.exit_code)

            # Log comparison differences if comparison failed
            if test_result.comparison and not test_result.comparison.matched:
                self.logger.error("  Comparison failed:")
                if test_result.comparison.differences:
                    diff_lines = test_result.comparison.differences.splitlines()
                    # Log first 20 lines of differences to avoid overwhelming the log
                    for line in diff_lines[:20]:
                        self.logger.error("    %s", line)
                    if len(diff_lines) > 20:
                        self.logger.error("    ... (%d more lines)", len(diff_lines) - 20)
        return test_result

    def _extract_check_file(self, case: TestCase) -> Path:
        """
        Extract CHECKDATA lines from the log file into a .check file.
        Equivalent to: grep CHECKDATA testXXX.log > testXXX.check
        """
        pattern = self.result_pattern
        check_name = wildcard_to_name(self.check_pattern, case.name)
        check_file = self.check_dir / check_name
        matched_lines: List[str] = []
        for line in case.log_file.read_text().splitlines():
            if pattern in line:
                matched_lines.append(line.strip())
        check_file.write_text("\n".join(matched_lines))
        return check_file

