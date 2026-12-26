"""
Compare test outputs against reference data
"""

import difflib
import math
from pathlib import Path
from typing import Optional, Dict, Tuple, List

from .models import ComparisonResult


class ResultComparator:
    """Provide comparison utilities for test outputs"""

    def __init__(self, tolerance: float = 0.0, mode: str = "strict", scale_map: Optional[Dict[str, float]] = None):
        """
        Args:
            tolerance: default numeric tolerance (not used for CHECKDATA rules).
            mode: 'strict' or 'loose' – controls scaling of CHECKDATA tolerances.
            scale_map: optional mapping from mode -> scale factor. If None,
                       defaults to {'strict': 1.0, 'loose': 5.0}.
        """
        # Default tolerance (not used in per-key CHECKDATA rules)
        self.tolerance = tolerance

        # Per-key CHECKDATA absolute tolerances for numerical comparison.
        # The keys are prefixes at the start of a CHECKDATA line.
        # You can add more rules here manually.
        self.checkdata_tolerances: Dict[str, float] = {
            # HF total energy tail drift 2~3.5e-7 across 7 hikun-vs-imp tests
            # (per-platform SCF/Fock numerics), exceeds old 2.0e-8.
            # bbsuo20261108
            "CHECKDATA:HF:ENERGY": 5.0e-7,
            # PBC quantities: MPEC+COSX numerical integration summed over
            # k-points gives stable per-platform offsets (test151 LiF FCC:
            # CellBondEne differs ~6.4e-6 from SCF step 1 on, converges to
            # a constant with identical 8-step SCF trajectory on both
            # platforms; FermiEnergy 5e-7). Not a code bug. bbsuo20261108
            "CHECKDATA:PBC:CELLBONDENE": 1.0e-5,
            "CHECKDATA:PBC:FERMIENERGY": 1.0e-6,
            "CHECKDATA:PBC:HOMOLUMOGAP": 1.0e-6,
            "CHECKDATA:MCSCF:MCENERGY": 1.0e-6,
            # Integer convergence-step count is threshold-edge sensitive: platform
            # numerics (gfortran vs ifx, ~1e-7 per-step drift) shift which step
            # crosses DeltaE<1e-6 first (test139 seg2: 6 vs 7, same final energy).
            # tol 1.0 => allow +/-1 step. bbsuo20261107
            "CHECKDATA:MCSCF:NITER": 1.0,
            # PT2 strongly amplifies tiny CI-coefficient differences (test139:
            # H0 main-CSF weight drifts 4e-5 -> SDSPT2 energy drifts 2.6e-5).
            # bbsuo20261107
            "CHECKDATA:MRPT2:PT2ENERGY": 5.0e-5,
            "CHECKDATA:GRAD:ERI_GRAD": 2.0e-5,
            "CHECKDATA:GRAD:TOT_GRAD": 2.0e-5,
            "CHECKDATA:GRAD:GS+EX": 3.0e-6,  # Tolerance for ground+excited state gradients
            "CHECKDATA:GRAD:NAC": 2.0e-4,  # Tolerance for non-adiabatic coupling gradients (all values compared)
            "CHECKDATA:GRAD:GS": 3.0e-6,  # Tolerance for ground state gradients (all values compared)
            "CHECKDATA:TDDFT:EXCITENE": 2.0e-4,
            "CHECKDATA:MRCI:ECI": 5.0e-8,
            "CHECKDATA:MRCI:ECI_DAV": 5.0e-8,
                        # 2026-11-09: 1e-7 -> 1e-6, per-platform drift observed up to
            # 4.0e-7 on test129 (same class as Eaa/Ebb/E(Double-Hybrid)).
"CHECKDATA:MP2:Eab": 1.0e-6,
            "CHECKDATA:MP2:Emp2": 1.0e-6,
            "CHECKDATA:MP2:Ecorr": 1.0e-6,
            "CHECKDATA:BDFOPT:OPTGEOM": 1.1e-4,  # Tolerance for optimized geometry coordinates (all values compared)
            "CHECKDATA:BDFOPT:HESSIAN": 1.1e-4,  # Tolerance for Hessian matrix elements (all values compared)
            "CHECKDATA:BDFOPT:FREQ": 1.0,  # Tolerance for vibrational frequencies (all values compared)
            # BUG-2026-005 multi-state (MSSM/MECP/CI) scalar anchors, test172-175.
            # MIXENERGY is an eigenvalue of the SO model Hamiltonian built from
            # two SCF/TDDFT energies (SCF noise ~1e-7); MIXGAPW1 carries the
            # raw gap and a weight; STATEGAPFAC carries the CI-PEN gap and
            # dV/d(de) (last-digit noise 4e-8 observed across identical runs);
            # HESSASYM is max|H-H^T| and is printed to 4 decimals (0.0000).
            "CHECKDATA:BDFOPT:MIXENERGY": 1.0e-7,
            "CHECKDATA:BDFOPT:MIXGAPW1": 1.0e-6,
            "CHECKDATA:BDFOPT:STATEGAPFAC": 1.0e-6,
            "CHECKDATA:BDFOPT:HESSASYM": 1.0e-4,
            # EOM-related quantities
            "CHECKDATA:EOMEESO:ECCSD": 1.0e-7,
            "CHECKDATA:EOMIPSO:EXCITEDSTATE": 1.0e-7,
            "CHECKDATA:EOMEASO:EXCITEDSTATE": 1.0e-7,
            # --- 2026-11-09: keys uncovered by hdf5-chkfil-primary daily runs ---
            # Tolerances set from observed max per-platform delta in
            # report_2026-11-09 (513b0391 vs 382a73f4 refs), >=~3-5x margin,
            # aligned with sibling classes. Wolfbing 2026-11-09: last-digit
            # drifts (test013/test055 class) are acceptable; cross-machine
            # numeric differences expected.
            "CHECKDATA:MP2:Eaa": 1.0e-6,             # obs 1.2e-7 (test013/129)
            "CHECKDATA:MP2:Ebb": 1.0e-6,             # obs 3.4e-7 (test129)
            "CHECKDATA:MP2:E(Double-Hybrid)": 1.0e-6, # obs 2.2e-7 (test129)
            "CHECKDATA:NMR:NR_GIAO_NMSC": 5.0e-4,    # obs 1.0e-4 (test055)
            "CHECKDATA:HESS:GS": 1.0e-2,             # obs 3.6e-3 (test138) [watch]
            "CHECKDATA:BDFOPT:CONVERGE": 5.0e-4,     # obs 7.5e-5 (test136)
            "CHECKDATA:NRCC:EOMEECCSDF": 5.0e-6,     # obs 1.0e-6 (test060)
            # EOMEECCSDS (singlet) has no table entry -> exact text match made
            # a 1-ulp drift fail (test060: 0.573622 vs ref 0.573623, OMP=16
            # vs OMP=8, amdcluster 2026-12-19). Same class as sibling
            # EOMEECCSDF. bbsuo20261219
            "CHECKDATA:NRCC:EOMIPCCSD": 5.0e-6,      # obs 1.0e-6 (test060, 2026-12-14 wolfbing: last-digit boundary flake; imp20214 local carry-back not yet upstream)
            "CHECKDATA:NRCC:EOMEECCSDS": 5.0e-6,     # obs 1.0e-6 (test060)
            # REM:VECT prints 5-decimal rounded components; no table entry
            # meant exact-text match, so a 1-ulp rounding drift failed
            # (test123: 0.68443 vs 0.68444, flaky across amdcluster runs
            # 2026-12-19). tol 2e-5 = one rounding step. bbsuo20261219
            "CHECKDATA:REM:VECT": 2.0e-5,            # obs 1 ulp (test123)
            # TDDFT:NTO_OCCUP prints 4-decimal rounded occupations; uncovered
            # key -> exact text. 1-step rounding drift failed (test119 imp20216
            # 2026-12-19: 0.2122 vs 0.2123). tol 2e-4 = one rounding step.
            # bbsuo20261219
            "CHECKDATA:TDDFT:NTO_OCCUP": 2.0e-4,     # obs 1 ulp (test119)
            # BDFOPT:THERMO prints 2-decimal thermochemistry; uncovered key ->
            # exact text. Last-digit drift failed (test162 imp20216 2026-12-19:
            # -6.42 vs -6.43). tol 2e-2 = one rounding step. bbsuo20261219
            "CHECKDATA:BDFOPT:THERMO": 2.0e-2,       # obs 1 ulp (test162)
            "CHECKDATA:RT-LR:DELTA_DIP": 1.0e-7,     # obs 1.2e-8 (test133)
            "CHECKDATA:SOBEDA:ELS": 5.0e-3,          # obs 1.0e-3 (test160)
            "CHECKDATA:SOC:ENERGY": 1.0e-2,          # obs 4.8e-3 (test107/130) [watch]
            "CHECKDATA:SOC:DIPMOM": 5.0e-3,          # obs 1.0e-3 (test107)
            "CHECKDATA:SOC:FOSC": 2.0e-4,            # obs 5.0e-5 (test107)
            "CHECKDATA:SQM:ENERGY": 1.0e-3,          # obs 1.8e-4 (test094)
            "CHECKDATA:TDDFT:ECD": 2.0e-3,           # obs 6.0e-4 (test149)
            # --- BDF-AIMD (test169-171, dev-jgao 9867210fe): MD trajectory
            # snapshot quantities. OMP force non-bit-reproducibility across
            # environments is exponentially amplified through 2 Verlet steps
            # into TEMP/MAX_FORCE/POTENTIAL/KINETIC; gen is bit-stable
            # run-to-run on one host (imp20214 3 runs identical) but the
            # author-platform refs diverge as tabulated. Fixed refs + exact
            # text match are structurally unstable for these keys.
            # Wolfbing ruling 2026-12-25: option B (chaos-quantity
            # desensitization, tol >=3x obs; TOTAL kept as the conservation
            # invariant). bbsuo20261225
            "CHECKDATA:AIMD:TOTAL": 2.0e-3,          # obs 7.1e-4 (test171 L22 vs ref)
            "CHECKDATA:AIMD:POTENTIAL": 4.0e-3,      # obs 1.22e-3 (test171 L20)
            "CHECKDATA:AIMD:KINETIC": 2.0e-3,        # obs 5.6e-4 (test170 L14)
            "CHECKDATA:AIMD:TEMP": 200.0,            # obs 59.1 K (test170 L16) [watch]
            "CHECKDATA:AIMD:MAX_FORCE": 1.0e-1,      # obs 2.5e-2 (test171 L24) [watch]
        }
        # Special relative tolerance for all ELECOUP quantities:
        # |gen - ref| / |ref| <= elecoup_relative_tol  -> treated as matched.
        # This is applied for any line starting with 'CHECKDATA:ELECOUP:'.
        self.elecoup_relative_tol = 0.05
        # Absolute floor (cm^-1) for the same ELECOUP lines: couplings between
        # near-degenerate states shift with the smallest wavefunction-
        # convergence change (state-mixing rotation), so a pure 5% relative
        # gate misfires on small denominators. Accept when EITHER the relative
        # OR the absolute gate passes. Observed: 27.6 cm^-1 (test062 ECOUPINT
        # 36.8 -> 64.4, 2026-12-19 amdcluster full run, waived by Wolfbing:
        # "ELECOUP unstable, cm-1 unit too small"); test078 ET2J-K 15.6 vs 15.7.
        # bbsuo20261219
        self.elecoup_abs_tol = 50.0  # cm^-1

        # BDFOPT:OPTGEOM blocks are compared orientation-invariantly (sorted
        # all-pairs distance multiset), because the reported frame is a
        # data-passing CONVENTION, not physics: the bdfopt rework unified the
        # text/H5 parent-frame contract (fac9129b1 WEAK fix + 90ce3bf62), and
        # inertia-eigenvector sign/degeneracy flips can still rotate the
        # printed coordinates between runs while the structure is unchanged.
        # The bohr-scale tolerance covers optimizer endpoint noise across
        # platforms (observed 1e-4..4.1e-3 bohr on test118/147/153,
        # 2026-12-19 two-platform check; user ruling: "结构没变，只是取向改变").
        # The per-line 1.1e-4 table entry above remains as the fallback for
        # files where the block path does not apply. bbsuo20261219
        self.bdfopt_optgeom_dist_tol = 5.0e-3

        # Apply tolerance scaling based on mode
        scale_map = scale_map or {"strict": 1.0, "loose": 5.0}
        scale = scale_map.get(mode, 1.0)
        if scale != 1.0:
            for key in list(self.checkdata_tolerances.keys()):
                self.checkdata_tolerances[key] *= scale
            # Optionally scale ELECOUP tolerances as well
            self.elecoup_relative_tol *= scale
            self.elecoup_abs_tol *= scale
            self.bdfopt_optgeom_dist_tol *= scale

    def compare_check_files(self, generated: Path, reference: Path) -> ComparisonResult:
        """
        Compare two CHECKDATA files line-by-line.

        Rules:
        - Ignore whitespace differences (collapse runs of spaces).
        - For known CHECKDATA keys, compare numeric values with
          key-specific tolerances (see self.checkdata_tolerances).
        - For other lines, require exact match after whitespace normalization.
        """
        if not generated.exists():
            return ComparisonResult(matched=False, differences=f"File not found: {generated}")
        if not reference.exists():
            return ComparisonResult(matched=False, differences=f"File not found: {reference}")

        gen_lines = generated.read_text().splitlines()
        ref_lines = reference.read_text().splitlines()

        if len(gen_lines) != len(ref_lines):
            diff = "\n".join(
                difflib.unified_diff(
                    ref_lines,
                    gen_lines,
                    fromfile=str(reference),
                    tofile=str(generated),
                    lineterm="",
                )
            )
            return ComparisonResult(
                matched=False,
                differences="Line count differs between generated and reference\n" + diff,
                details={"generated_lines": len(gen_lines), "reference_lines": len(ref_lines)},
            )

        mismatches: List[str] = []

        # --- BDFOPT:OPTGEOM frame-invariant block comparison -----------------
        # Optimized-geometry CHECKDATA blocks are raw Cartesian coordinates in
        # the standard-orientation frame, whose choice is a data-passing
        # convention (bdfopt text/H5 parent-frame contract, 90ce3bf62; the
        # 2026-11-24 test003/120 bifurcation case proved both channels
        # converge to the same minimum with identical internal coordinates
        # while check's line-by-line Cartesian comparison flagged the frame
        # difference as FAILED). Compare the block orientation-invariantly:
        # sorted all-pairs distance multiset with a bohr-scale tolerance that
        # covers optimizer endpoint noise across platforms (observed
        # 1e-4..4.1e-3 bohr on test118/147/153, 2026-12-19). Lines consumed
        # by the block are excluded from the per-line loop below; when the
        # block path does not apply (no coordinate lines, index sets differ,
        # unparsable lines) the ordinary per-line path stays in charge.
        # bbsuo20261219
        optgeom_handled = self._compare_optgeom_block(gen_lines, ref_lines, mismatches)

        for idx, (g_line, r_line) in enumerate(zip(gen_lines, ref_lines), start=1):
            if idx in optgeom_handled:
                continue
            g_norm = " ".join(g_line.split())
            r_norm = " ".join(r_line.split())

            # Skip completely empty lines after normalization
            if not g_norm and not r_norm:
                continue

            # Ignore all differences for SO2EINT lines as requested
            if g_norm.startswith("CHECKDATA:XUANYUAN:SO2EINT") and r_norm.startswith(
                "CHECKDATA:XUANYUAN:SO2EINT"
            ):
                continue

            # Try per-key numeric comparison for known CHECKDATA prefixes
            handled_numeric = False
            for key, tol in self.checkdata_tolerances.items():
                if g_norm.startswith(key) and r_norm.startswith(key):
                    # Special handling for keys with multiple float values - compare all floats
                    multi_value_keys = [
                        "CHECKDATA:GRAD:GS+EX",
                        "CHECKDATA:GRAD:NAC",
                        "CHECKDATA:GRAD:GS",
                        "CHECKDATA:BDFOPT:OPTGEOM",
                        "CHECKDATA:BDFOPT:HESSIAN",
                        "CHECKDATA:BDFOPT:FREQ",
                        "CHECKDATA:BDFOPT:MIXGAPW1",
                        "CHECKDATA:BDFOPT:STATEGAPFAC",
                        "CHECKDATA:NMR:NR_GIAO_NMSC",
                        "CHECKDATA:HESS:GS",
                        "CHECKDATA:SOC:ENERGY",
                        "CHECKDATA:SOC:DIPMOM",
                        "CHECKDATA:SOC:FOSC",
                        "CHECKDATA:RT-LR:DELTA_DIP",
                        "CHECKDATA:SOBEDA:ELS",
                        "CHECKDATA:TDDFT:ECD",
                        "CHECKDATA:BDFOPT:CONVERGE",
                    ]
                    if key in multi_value_keys:
                        g_floats, r_floats, ok = self._extract_all_floats(g_norm, r_norm)
                        if not ok:
                            # Fallback: require exact normalized equality if parsing failed
                            if g_norm != r_norm:
                                mismatches.append(f"Line {idx}: text mismatch\n  gen: {g_norm}\n  ref: {r_norm}")
                        else:
                            if len(g_floats) != len(r_floats):
                                mismatches.append(
                                    f"Line {idx}: {key} has different number of values\n"
                                    f"  gen: {len(g_floats)} values\n"
                                    f"  ref: {len(r_floats)} values"
                                )
                            else:
                                # Compare each float value
                                for i, (g_val, r_val) in enumerate(zip(g_floats, r_floats)):
                                    if abs(g_val - r_val) > tol:
                                        mismatches.append(
                                            f"Line {idx}: {key} value {i+1} differs beyond tolerance {tol}\n"
                                            f"  gen: {g_val}\n"
                                            f"  ref: {r_val}"
                                        )
                    else:
                        # For other keys, compare only the last float (existing behavior)
                        g_val, r_val, ok = self._extract_last_float(g_norm, r_norm)
                        if not ok:
                            # Fallback: require exact normalized equality if parsing failed
                            if g_norm != r_norm:
                                mismatches.append(f"Line {idx}: text mismatch\n  gen: {g_norm}\n  ref: {r_norm}")
                        else:
                            if abs(g_val - r_val) > tol:
                                mismatches.append(
                                    f"Line {idx}: {key} differs beyond tolerance {tol}\n"
                                    f"  gen: {g_val}\n"
                                    f"  ref: {r_val}"
                                )
                    handled_numeric = True
                    break

            # Relative-tolerance rule for all ELECOUP quantities
            if not handled_numeric and g_norm.startswith("CHECKDATA:ELECOUP:") and r_norm.startswith(
                "CHECKDATA:ELECOUP:"
            ):
                g_val, r_val, ok = self._extract_last_float(g_norm, r_norm)
                if not ok:
                    if g_norm != r_norm:
                        mismatches.append(f"Line {idx}: text mismatch\n  gen: {g_norm}\n  ref: {r_norm}")
                else:
                    abs_err = abs(g_val - r_val)
                    if r_val == 0.0:
                        rel_err = float("inf") if g_val != 0.0 else 0.0
                    else:
                        rel_err = abs(g_val - r_val) / abs(r_val)
                    if rel_err > self.elecoup_relative_tol and abs_err > self.elecoup_abs_tol:
                        mismatches.append(
                            f"Line {idx}: CHECKDATA:ELECOUP beyond tolerance "
                            f"(rel {rel_err:.6f} > {self.elecoup_relative_tol}, "
                            f"abs {abs_err:.1f} > {self.elecoup_abs_tol} cm^-1)\n"
                            f"  gen: {g_val}\n"
                            f"  ref: {r_val}"
                        )
                handled_numeric = True

            if handled_numeric:
                continue

            # For non-special lines, require exact match ignoring redundant whitespace
            if g_norm != r_norm:
                mismatches.append(f"Line {idx}: text mismatch\n  gen: {g_norm}\n  ref: {r_norm}")

        if not mismatches:
            return ComparisonResult(matched=True)

        return ComparisonResult(
            matched=False,
            differences="CHECKDATA comparison failed:\n" + "\n".join(mismatches),
            details={"mismatch_count": len(mismatches)},
        )

    @staticmethod
    def _parse_optgeom_coords(lines: List[str]) -> Dict[int, Tuple[float, float, float]]:
        """
        Collect BDFOPT:OPTGEOM coordinate lines.

        Returns {1-based line index: (x, y, z)}. Lines whose trailing tokens
        do not yield three floats are ignored (they fall through to the
        ordinary per-line comparison).
        """
        coords: Dict[int, Tuple[float, float, float]] = {}
        for idx, line in enumerate(lines, start=1):
            norm = " ".join(line.split())
            if not norm.startswith("CHECKDATA:BDFOPT:OPTGEOM"):
                continue
            vals: List[float] = []
            for token in norm.split()[1:]:
                try:
                    vals.append(float(token))
                except ValueError:
                    # Fortran D-exponent (e.g. 0.16D-05)
                    try:
                        vals.append(float(token.replace("D", "E").replace("d", "e")))
                    except ValueError:
                        continue
            if len(vals) >= 3:
                coords[idx] = (vals[-3], vals[-2], vals[-1])
        return coords

    def _compare_optgeom_block(
        self,
        gen_lines: List[str],
        ref_lines: List[str],
        mismatches: List[str],
    ) -> set:
        """
        Orientation-invariant comparison of the BDFOPT:OPTGEOM coordinate
        blocks: sorted all-pairs distance multiset with
        self.bdfopt_optgeom_dist_tol (bohr).

        Returns the set of 1-based line indices consumed by the block
        comparison (empty when the block path does not apply, so the
        ordinary per-line path stays in charge). On failure, a single
        block-level mismatch is appended to `mismatches`.
        """
        g_coords = self._parse_optgeom_coords(gen_lines)
        r_coords = self._parse_optgeom_coords(ref_lines)
        if not g_coords or not r_coords or set(g_coords) != set(r_coords):
            return set()
        idxs = sorted(g_coords)
        pts_g = [g_coords[i] for i in idxs]
        pts_r = [r_coords[i] for i in idxs]

        def distances(pts):
            ds = []
            for a in range(len(pts)):
                for b in range(a + 1, len(pts)):
                    ds.append(
                        math.sqrt(sum((pts[a][k] - pts[b][k]) ** 2 for k in range(3)))
                    )
            ds.sort()
            return ds

        g_d = distances(pts_g)
        r_d = distances(pts_r)
        worst = max((abs(a - b) for a, b in zip(g_d, r_d)), default=0.0)
        if worst <= self.bdfopt_optgeom_dist_tol:
            return set(idxs)
        mismatches.append(
            f"BDFOPT:OPTGEOM block differs beyond orientation-invariant "
            f"distance tolerance {self.bdfopt_optgeom_dist_tol} bohr "
            f"(max |dd| = {worst:.2e} over {len(g_d)} atom-pair distances; "
            f"frames are a data-passing convention, bbsuo20261219)"
        )
        return set(idxs)

    @staticmethod
    def _extract_last_float(gen: str, ref: str) -> Tuple[float, float, bool]:
        """
        Extract the last float from each normalized line.
        Returns (gen_value, ref_value, success_flag).
        """
        def last_float(s: str) -> Optional[float]:
            for token in reversed(s.split()):
                try:
                    return float(token)
                except ValueError:
                    # Fortran D-exponent (e.g. 0.16D-05)
                    try:
                        return float(token.replace("D", "E").replace("d", "e"))
                    except ValueError:
                        continue
            return None

        g_val = last_float(gen)
        r_val = last_float(ref)
        if g_val is None or r_val is None:
            return 0.0, 0.0, False
        return g_val, r_val, True

    @staticmethod
    def _extract_all_floats(gen: str, ref: str) -> Tuple[List[float], List[float], bool]:
        """
        Extract all float values from each normalized line.
        Returns (gen_floats, ref_floats, success_flag).
        """
        def extract_floats(s: str) -> List[float]:
            floats = []
            for token in s.split():
                try:
                    floats.append(float(token))
                except ValueError:
                    # Fortran D-exponent (e.g. 0.16D-05)
                    try:
                        floats.append(float(token.replace("D", "E").replace("d", "e")))
                    except ValueError:
                        continue
            return floats

        g_floats = extract_floats(gen)
        r_floats = extract_floats(ref)
        if not g_floats or not r_floats:
            return [], [], False
        return g_floats, r_floats, True

