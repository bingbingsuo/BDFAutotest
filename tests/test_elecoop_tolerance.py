"""Tests for the ELECOUP tolerance rule (relative 5% OR absolute 50 cm^-1 floor).

Couplings between near-degenerate states shift with the smallest
wavefunction-convergence change (state-mixing rotation), so a pure relative
gate misfires on small denominators. bbsuo20261219.
"""
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.result_comparator import ResultComparator  # noqa: E402


def _compare(tmp_path: Path, gen_line: str, ref_line: str, mode: str = "strict"):
    gen = tmp_path / "gen.check"
    ref = tmp_path / "ref.check"
    gen.parent.mkdir(parents=True, exist_ok=True)
    gen.write_text(gen_line + "\n")
    ref.write_text(ref_line + "\n")
    return ResultComparator(mode=mode).compare_check_files(gen, ref)


def test_relative_gate_passes_small_drift(tmp_path):
    res = _compare(
        tmp_path,
        "CHECKDATA:ELECOUP:ET2J-K:             15.6",
        "CHECKDATA:ELECOUP:ET2J-K:             15.7",
    )
    assert res.matched


def test_absolute_floor_passes_test062_class(tmp_path):
    # Real test062 case: 36.8 -> 64.4 (rel 75%, abs 27.6 cm^-1 <= 50 floor).
    res = _compare(
        tmp_path,
        "CHECKDATA:ELECOUP:ECOUPINT:             58.1              3.1             64.4",
        "CHECKDATA:ELECOUP:ECOUPINT:             33.0              1.9             36.8",
    )
    assert res.matched


def test_beyond_both_gates_fails(tmp_path):
    # rel 158% and abs 58.2 cm^-1: outside both gates -> must still fail.
    res = _compare(
        tmp_path,
        "CHECKDATA:ELECOUP:ECOUPINT:             95.0",
        "CHECKDATA:ELECOUP:ECOUPINT:             36.8",
    )
    assert not res.matched
    assert "beyond tolerance" in (res.differences or "")


def test_zero_reference_uses_absolute_floor(tmp_path):
    small = _compare(
        tmp_path,
        "CHECKDATA:ELECOUP:ECOUPINT:             20.0",
        "CHECKDATA:ELECOUP:ECOUPINT:              0.0",
    )
    assert small.matched  # abs 20 <= 50

    big = _compare(
        tmp_path / "big",
        "CHECKDATA:ELECOUP:ECOUPINT:             80.0",
        "CHECKDATA:ELECOUP:ECOUPINT:              0.0",
    )
    assert not big.matched  # abs 80 > 50


def test_loose_mode_scales_both_tolerances(tmp_path):
    # strict fails (58.2 > 50), loose (x5: abs 250) passes.
    strict = _compare(
        tmp_path,
        "CHECKDATA:ELECOUP:ECOUPINT:             95.0",
        "CHECKDATA:ELECOUP:ECOUPINT:             36.8",
    )
    loose = _compare(
        tmp_path / "l",
        "CHECKDATA:ELECOUP:ECOUPINT:             95.0",
        "CHECKDATA:ELECOUP:ECOUPINT:             36.8",
        mode="loose",
    )
    assert not strict.matched
    assert loose.matched
