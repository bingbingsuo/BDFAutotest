"""
BDFOPT:OPTGEOM frame-invariant block comparison.

The reported optimized-geometry frame is a bdfopt data-passing convention
(text/H5 parent-frame contract, 90ce3bf62), not physics: the same converged
structure legitimately prints rotated (inertia-eigenvector sign flips) on
different runs/platforms, and optimizer endpoints wobble at
convergence-tolerance scale (~1e-3 bohr). The comparator therefore judges
the OPTGEOM block by its sorted all-pairs distance multiset
(bdfopt_optgeom_dist_tol, bohr) instead of line-by-line Cartesian values.
User ruling 2026-12-19: "结构没变，只是取向改变".
"""

import math
from pathlib import Path

import pytest

from src.result_comparator import ResultComparator


def _atom_lines(coords):
    return [
        f"  CHECKDATA:BDFOPT:OPTGEOM:  {c[0]:14.6f}  {c[1]:14.6f}  {c[2]:14.6f}"
        for c in coords
    ]


def _wrap(coord_lines, natom):
    return "\n".join(
        [
            "CHECKDATA:COMPASS:C(1)",
            f"  CHECKDATA:COMPASS:NATOM :  {natom}",
            "  CHECKDATA:COMPASS:NBAS  :  40",
            *coord_lines,
            "  CHECKDATA:BDFOPT:CONVERGE:  0.00031  0.00021  1",
        ]
    )


# A small asymmetric molecule (pairwise distances all distinct).
BASE_COORDS = [
    (0.0000, 0.0000, 0.0000),
    (2.0500, 0.0000, 0.0000),
    (-0.6000, 1.9000, 0.0000),
    (0.3000, -0.4000, 1.7000),
]


def _rotate_z(coords, theta):
    ct, st = math.cos(theta), math.sin(theta)
    return [(x * ct - y * st, x * st + y * ct, z) for x, y, z in coords]


def _mirror_x(coords):
    return [(-x, y, z) for x, y, z in coords]


def _translate(coords, d):
    return [(x + d[0], y + d[1], z + d[2]) for x, y, z in coords]


def _compare(tmp_path, ref_text, gen_text):
    ref = tmp_path / "ref.check"
    gen = tmp_path / "gen.check"
    ref.write_text(ref_text)
    gen.write_text(gen_text)
    return ResultComparator().compare_check_files(gen, ref)


class TestOptGeomFrameInvariance:
    def test_rotation_and_translation_match(self, tmp_path):
        """Same structure, different frame: must pass."""
        ref = _wrap(_atom_lines(BASE_COORDS), 4)
        gen = _wrap(_atom_lines(_translate(_rotate_z(BASE_COORDS, 0.7), (3.0, -2.0, 5.0))), 4)
        result = _compare(tmp_path, ref, gen)
        assert result.matched, result.differences

    def test_reflection_matches(self, tmp_path):
        """Improper rotation (mirror) is also just a frame change: must pass."""
        ref = _wrap(_atom_lines(BASE_COORDS), 4)
        gen = _wrap(_atom_lines(_mirror_x(BASE_COORDS)), 4)
        result = _compare(tmp_path, ref, gen)
        assert result.matched, result.differences

    def test_convergence_noise_within_tol_matches(self, tmp_path):
        """Sub-tolerance coordinate noise (2e-4 bohr per axis) passes."""
        noisy = [(x + 2e-4, y - 2e-4, z + 1e-4) for x, y, z in BASE_COORDS]
        ref = _wrap(_atom_lines(BASE_COORDS), 4)
        gen = _wrap(_atom_lines(noisy), 4)
        result = _compare(tmp_path, ref, gen)
        assert result.matched, result.differences

    def test_bond_stretched_beyond_tol_fails(self, tmp_path):
        """A real structural change (0.1 bohr bond stretch) must fail."""
        stretched = list(BASE_COORDS)
        stretched[1] = (stretched[1][0] + 0.1, stretched[1][1], stretched[1][2])
        ref = _wrap(_atom_lines(BASE_COORDS), 4)
        gen = _wrap(_atom_lines(stretched), 4)
        result = _compare(tmp_path, ref, gen)
        assert not result.matched
        assert "orientation-invariant" in (result.differences or "")

    def test_loose_mode_scales_distance_tol(self, tmp_path):
        """loose mode x5: a 0.15 bohr stretch fails strict but passes loose."""
        stretched = list(BASE_COORDS)
        stretched[1] = (stretched[1][0] + 0.15, stretched[1][1], stretched[1][2])
        ref = _wrap(_atom_lines(BASE_COORDS), 4)
        gen = _wrap(_atom_lines(stretched), 4)
        ref_p, gen_p = tmp_path / "r.check", tmp_path / "g.check"
        ref_p.write_text(ref)
        gen_p.write_text(gen)
        strict = ResultComparator(mode="strict").compare_check_files(gen_p, ref_p)
        loose = ResultComparator(mode="loose").compare_check_files(gen_p, ref_p)
        assert not strict.matched
        assert loose.matched


class TestOptGeomRealFiles:
    """Regression anchors: the 2026-12-19 two-platform divergence cases."""

    @pytest.mark.parametrize(
        "test_name",
        ["test064", "test118", "test147", "test153"],
    )
    def test_real_frames_match_stale_refs(self, tmp_path, test_name):
        """Stale refs vs fresh amd/imp generations: same structure, frames differ."""
        home = Path.home()
        ref = home / "workspace/bdf-pkg-full/tests/check" / f"{test_name}.check"
        amd = home / ".hermes/cache/scratch/refgen/amd_opt" / f"{test_name}.check"
        imp = home / ".hermes/cache/scratch/refgen/imp_opt" / f"{test_name}.check"
        if not (ref.exists() and amd.exists() and imp.exists()):
            pytest.skip("real-file fixtures not present on this host")
        cmp = ResultComparator()
        assert cmp.compare_check_files(amd, ref).matched
        assert cmp.compare_check_files(imp, ref).matched
