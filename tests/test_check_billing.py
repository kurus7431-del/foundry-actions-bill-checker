import csv
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "github-usage.csv"
STATEMENT = ROOT / "examples" / "statement.json"
HEADERS = ["date", "product", "sku", "net_amount", "username", "organization", "repository", "workflow_path", "cost_center_name"]


class BillCheckerTests(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.directory = Path(temp_dir.name)
        self.details = self.directory / "report.json"

    def run_checker(self, csv_path=EXAMPLE, *flags):
        return subprocess.run(
            [sys.executable, "-B", str(ROOT / "check_billing.py"), str(csv_path),
             "--start", "2026-11-01", "--end", "2026-11-02", "--currency", "USD", *flags],
            capture_output=True, encoding="utf-8", check=False,
        )

    def write_csv(self, rows, columns=HEADERS):
        path = self.directory / "test.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle, quoting=csv.QUOTE_ALL)
            writer.writerow(columns)
            writer.writerows(rows)
        return path

    def write_statement(self, **changes):
        record = json.loads(STATEMENT.read_text(encoding="utf-8"))
        record.update(changes)
        path = self.directory / "statement.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        return path

    def test_example_uses_inclusive_dates_and_exact_net(self):
        result = self.run_checker(EXAMPLE, "--statement-json", str(STATEMENT), "--details-json", str(self.details))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("GitHub Actions usage: 0.0196 USD", result.stdout)
        self.assertIn("Supplied statement total: 0.02 USD", result.stdout)
        self.assertIn("Statement less selected usage: 0.0004 USD", result.stdout)
        self.assertNotIn("demo-team", result.stdout + result.stderr)
        report = json.loads(self.details.read_text(encoding="utf-8"))
        self.assertEqual(report["rows"], {"selected": 3, "other_product": 1, "outside_period": 1})
        self.assertEqual(report["comparison"], "unmatched")
        self.assertEqual(report["unmatched_delta"], "0.0004")
        self.assertEqual([row["line"] for row in report["source_rows"]], [3, 5, 6])
        self.assertEqual(sum(group["net_amount"] == "0.019" for group in report["grouped_totals"]), 1)
        self.assertNotIn("demo-user", self.details.read_text(encoding="utf-8"))

    def test_exact_match_and_quiet_output(self):
        statement = self.write_statement(net_amount="0.019600")
        result = self.run_checker(EXAMPLE, "--statement-json", str(statement), "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "Foundry billing check completed. Statement comparison: matched.\n")

    def test_bom_new_optional_columns_scientific_and_high_precision(self):
        repo = "repo, private"
        short_row = ["2026-11-01", "actions", "runner", "-1e-35", "private-name", "", repo, "", "", "unused"]
        long_row = ["2026-11-01", "actions", "runner", "123456789012345678901234567890.0123", "", "", repo, "", "", ""]
        path = self.write_csv([short_row, long_row], HEADERS + ["user_id"])
        result = self.run_checker(path, "--details-json", str(self.details))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(self.details.read_text(encoding="utf-8"))
        self.assertEqual(report["usage_net_amount"], "123456789012345678901234567890.01229999999999999999999999999999999")
        self.assertEqual(report["grouped_totals"][0]["net_amount"], report["usage_net_amount"])
        self.assertEqual(report["grouped_totals"][0]["repository"], repo)
        self.assertNotIn("private-name", self.details.read_text(encoding="utf-8"))

    def test_incompatible_statement_metadata_is_rejected(self):
        for changes, text in [({"end": "2026-11-03"}, "dates"), ({"currency": "EUR"}, "currency"),
                              ({"scope": "full-invoice"}, "scope"), ({"net_amount": 0.02}, "net_amount")]:
            with self.subTest(changes=changes):
                statement = self.write_statement(**changes)
                result = self.run_checker(EXAMPLE, "--statement-json", str(statement))
                self.assertEqual(result.returncode, 2)
                self.assertIn(text, result.stderr)

    def test_no_rows_does_not_report_a_statement_match(self):
        path = self.write_csv([["2026-11-01", "Copilot", "AI", "0", "", "", "", "", ""]])
        statement = self.write_statement(net_amount="0")
        result = self.run_checker(path, "--statement-json", str(statement), "--details-json", str(self.details))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(self.details.read_text(encoding="utf-8"))
        self.assertEqual(report["comparison"], "insufficient_data")
        self.assertIsNone(report["unmatched_delta"])

    def test_bad_rows_and_amounts_are_rejected_without_echoing_values(self):
        base = ["2026-11-01", "Actions", "runner", "2", "secret-user", "", "", "", ""]
        for index, value, message in [(0, "2026-11-31", "date"), (3, "secret-amount", "net_amount"),
                                       (3, "NaN", "net_amount"), (3, "1E9999", "net_amount")]:
            with self.subTest(value=value):
                row = base.copy()
                row[index] = value
                result = self.run_checker(self.write_csv([row]), "--quiet")
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertNotIn(value, result.stderr)
                self.assertNotIn("secret-user", result.stderr)
        result = self.run_checker(self.write_csv([base[:-1]]))
        self.assertEqual(result.returncode, 2)
        self.assertIn("different number of fields", result.stderr)

    def test_selected_currency_column_must_agree(self):
        row = ["2026-11-01", "Actions", "runner", "2", "", "", "", "", "", "EUR"]
        result = self.run_checker(self.write_csv([row], HEADERS + ["currency"]))
        self.assertEqual(result.returncode, 2)
        self.assertIn("currency does not match", result.stderr)

    def test_more_than_31_inclusive_dates_is_rejected(self):
        result = self.run_checker(EXAMPLE, "--end", "2026-12-02")
        self.assertEqual(result.returncode, 2)
        self.assertIn("31 included dates", result.stderr)

    def test_duplicate_groups_are_rejected_and_distinct_users_are_preserved(self):
        row = ["2026-11-01", "Actions", "runner", "2", "", "", "", "", "", "account-1"]
        distinct = row[:-1] + ["account-2"]
        result = self.run_checker(self.write_csv([row, distinct], HEADERS + ["user_id"]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("GitHub Actions usage: 4 USD", result.stdout)
        amended = row.copy()
        amended[3] = "3"
        for second_row in (row, amended):
            with self.subTest(second_row=second_row):
                result = self.run_checker(self.write_csv([row, second_row], HEADERS + ["user_id"]))
                self.assertEqual(result.returncode, 2)
                self.assertIn("repeats a billing group", result.stderr)

    def test_details_output_does_not_overwrite_file(self):
        self.details.write_text("Existing data", encoding="utf-8")
        result = self.run_checker(EXAMPLE, "--details-json", str(self.details))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.details.read_text(encoding="utf-8"), "Existing data")

    @unittest.skipUnless(os.name == "posix", "POSIX permission bits required")
    def test_details_output_is_private_on_posix(self):
        result = self.run_checker(EXAMPLE, "--details-json", str(self.details))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stat.S_IMODE(self.details.stat().st_mode) & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
