"""Check the published Sol allocation without credentials or inference."""
import csv
import hashlib
import json
from pathlib import Path
import unittest

from study.runner import REVISION, matrix

ROOT = Path(__file__).resolve().parents[1]


class PublishedRuns(unittest.TestCase):
    def test_manifests_and_results_at_article_cutoff(self):
        with (ROOT / "results.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 29)
        for cohort, name, size, fingerprint in (
            ("pilot", "pilot", 8, "0b07f80ae4fc30bf9c16461ff6dd16f7a87486aade38aa2e837ba6680007135a"),
            ("horizon", "horizon-exploratory", 16, "0e37a53e72c937103756735401f65a9fed7bfcbd51f3d0743201cab580db1d8a"),
        ):
            manifest = ROOT / "configs" / f"research-eval.{name}.json"
            config = json.loads(manifest.read_text())
            self.assertEqual(hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
                             fingerprint)
            cells = matrix(config)
            self.assertEqual(len(cells), size)
            scored = []
            for row in rows:
                if row["cohort"] != cohort:
                    continue
                index = int(row["cell"])
                self.assertEqual(cells[index], (row["task"], row["model"], row["config"],
                                                row["effort"], 1))
                self.assertEqual(row["revision"], REVISION)
                self.assertEqual(row["task_digest"], config["task_digests"][row["task"]])
                if int(row["official"]):
                    scored.append(index)
            # The last archive cell completed after the results.csv cutoff.
            self.assertEqual(sorted(scored), list(range(8 if cohort == "pilot" else 15)))

    def test_only_custom_harness_is_available(self):
        cfg = json.loads((ROOT / "configs/research-eval.pilot.json").read_text())
        with self.assertRaisesRegex(ValueError, "Unknown harness"):
            matrix(dict(cfg, harness="codex_dynamic"))
