"""The handoff's reference numbers are reproduced from the final analysis on disk.

Skipped where C:\\zw\\thesis-results\\final or the raw Runs are not present (bench PC only).
Needs no matplotlib: only the numbers are computed.

    python -m unittest discover -s tools/plots
"""
import unittest
from pathlib import Path

import plot_campaign_results as p

RESULTS = Path(r"C:\zw\thesis-results")
DATA = Path(r"C:\zw\bench-data")


@unittest.skipUnless((RESULTS / "final" / "step7.json").exists() and DATA.exists(),
                     "campaign results not on this machine")
class ReferenceNumbers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = p.compute_numbers(RESULTS, DATA)

    def test_reference_table(self):
        rows = p.check_reference(self.r["main"], self.r["base"], self.r["step7"])
        failed = [row[:3] for row in rows if not row[4]]
        self.assertEqual(failed, [])

    def test_delivery_and_sensitivity(self):
        c300 = self.r["numbers"]["conditions"]["300s"]
        d = c300["delivery"]["proposto"]
        self.assertEqual((d["received"], d["complete"]), (39, 43))
        self.assertEqual(round(c300["sensitivity"]["E_mJ_per_arrived"]), 7749)
        self.assertAlmostEqual(c300["sensitivity"]["R_pct"], 86.5, delta=0.05)

    def test_phase_energies_sum_to_e_cycle(self):
        for cond in self.r["numbers"]["conditions"].values():
            prop = cond["proposto"]
            total = sum(ph["E_mJ"] for ph in prop["phases"].values())
            self.assertAlmostEqual(total, prop["E_mJ"]["mean"], places=6)

    def test_comma(self):
        self.assertEqual(p.comma(-61.26, 1), "\u221261,3")
        self.assertEqual(p.comma(11569.29, 1, group=True), "11 569,3")


if __name__ == "__main__":
    unittest.main()
