"""Boundary, corruption, isolation, and CLI checks for Step 1 (standard library only)."""

import csv
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from IOG import save_audit
from prove.prove_validator import REQUIRED_COLUMNS, audit_market_csv, read_holidays
from settings.time import KST, build_context, parse_as_of, parse_date, week_bounds


ROOT = Path(__file__).resolve().parents[1]
AS_OF = "2026-11-04T18:00:00+09:00"


def market_row(day="11/02/2026", **changes):
    row = dict(zip(REQUIRED_COLUMNS, [day, "1,234.5", "1,230.0", "1,240.0", "1,220.0", "2.90M", "+1.25%"]))
    row.update(changes)
    return row


class TimeTests(unittest.TestCase):
    def test_utc_conversion_changes_kst_date(self):
        result = parse_as_of("2026-11-07T15:00:00Z")
        self.assertEqual(result, datetime(2026, 11, 8, 0, 0, tzinfo=KST))

    def test_naive_timestamp_means_kst(self):
        self.assertEqual(parse_as_of("2026-11-04T18:00:00").utcoffset().total_seconds(), 9 * 3600)

    def test_date_only_timestamp_and_invalid_calendar_date_rejected(self):
        for value in ["2026-11-04", "2026-02-30T12:00:00", "not-a-time"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_as_of(value)
        with self.assertRaises(ValueError):
            parse_date("20261104")

    def test_sunday_is_current_week_start(self):
        self.assertEqual(week_bounds(date(2026, 11, 8)), (date(2026, 11, 8), date(2026, 11, 14)))
        self.assertEqual(week_bounds(date(2026, 11, 8), next_week=True), (date(2026, 11, 15), date(2026, 11, 21)))

    def test_next_week_crosses_year(self):
        self.assertEqual(week_bounds(date(2026, 12, 31), next_week=True), (date(2027, 1, 3), date(2027, 1, 9)))

    def test_game_date_is_separate_from_information_cutoff(self):
        context = build_context(as_of=AS_OF, game_date=date(2026, 11, 15), endgame_date=date(2026, 12, 4))
        self.assertEqual(context.as_of.date(), date(2026, 11, 4))
        self.assertEqual(context.plan_start, date(2026, 11, 22))

    def test_endgame_is_flagged_without_inventing_inclusion_rule(self):
        context = build_context(as_of=AS_OF, endgame_date=date(2026, 11, 10))
        self.assertEqual(context.plan_end, date(2026, 11, 14))
        self.assertTrue(context.to_dict()["plan_exceeds_endgame"])
        self.assertEqual(context.to_dict()["endgame_inclusion_and_settlement"], "unverified")


class MarketFixtures(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write_csv(self, rows, name="market.csv", header=REQUIRED_COLUMNS):
        path = self.root / name
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def audit(self, rows, product="P1", **kwargs):
        return audit_market_csv(self.write_csv(rows), product, as_of=AS_OF, **kwargs)


class MarketTests(MarketFixtures):
    def test_p1_filter_overlap_and_cutoff_do_not_double_count(self):
        audit = self.audit([market_row(day) for day in [
            "05/04/2018", "05/05/2018", "03/17/2024", "10/06/2025", "05/08/2018", "11/04/2026", "11/05/2026",
        ]])
        self.assertEqual([r["date"] for r in audit.observations], ["2018-05-08"])
        self.assertEqual(audit.date_policy_retained_rows, 3)
        self.assertEqual(audit.rows_read, len(audit.exclusions) + len(audit.observations))
        overlap = next(r for r in audit.exclusions if r["date"] == "2024-03-17")
        self.assertEqual(overlap["reasons"], ["p1_weekend", "p1_explicit_exclusion"])
        start = next(r for r in audit.exclusions if r["date"] == "2018-05-05")
        self.assertNotIn("before_p1_start", start["reasons"])

    def test_p1_policy_is_not_applied_to_p2(self):
        audit = self.audit([market_row(day) for day in ["05/04/2018", "03/17/2024", "10/06/2025"]], "P2")
        self.assertEqual(len(audit.observations), 3)
        self.assertEqual(audit.exclusions, [])

    def test_provided_holiday_only_affects_p1(self):
        rows = [market_row("11/02/2026"), market_row("11/03/2026")]
        holidays = frozenset({date(2026, 11, 2)})
        p1 = self.audit(rows, p1_holidays=holidays)
        p2 = self.audit(rows, "P2", p1_holidays=holidays)
        self.assertEqual([r["date"] for r in p1.observations], ["2026-11-03"])
        self.assertEqual(len(p2.observations), 2)
        self.assertIn("unverified", p1.calendar_status)

    def test_same_day_is_excluded_even_after_scheduled_p1_close(self):
        audit = self.audit([market_row("11/03/2026"), market_row("11/04/2026"), market_row("11/05/2026")])
        self.assertEqual([r["date"] for r in audit.observations], ["2026-11-03"])
        self.assertEqual(audit.exclusions[0]["reasons"], ["as_of_date_close_unconfirmed"])
        self.assertEqual(audit.exclusions[1]["reasons"], ["after_as_of_date"])
        row = audit.observations[0]
        self.assertIsNone(row["available_at"])
        self.assertIsNone(row["close_confirmed"])
        self.assertFalse(row["forecast_usable"])
        self.assertFalse(audit.to_dict()["forecast_ready"])

    def test_all_duplicate_copies_are_excluded(self):
        audit = self.audit([market_row(), market_row(Price="1,235"), market_row("11/03/2026")])
        self.assertTrue(audit.has_errors)
        self.assertEqual(len(audit.exclusions), 2)
        self.assertEqual([r["date"] for r in audit.observations], ["2026-11-03"])
        self.assertTrue(all(r["reasons"] == ["duplicate_date"] for r in audit.exclusions))

    def test_invalid_price_values_are_excluded(self):
        for value in ["NaN", "Infinity", "-1", "0", "12,34", ""]:
            with self.subTest(value=value):
                audit = self.audit([market_row(Price=value), market_row("11/03/2026")])
                self.assertTrue(audit.has_errors)
                self.assertEqual(len(audit.observations), 1)
                self.assertIn("invalid_price", audit.exclusions[0]["reasons"])

    def test_unknown_ohlc_inconsistency_is_retained_and_flagged(self):
        audit = self.audit([market_row(Open="9,999")], "P2")
        self.assertFalse(audit.has_errors)
        self.assertEqual(len(audit.observations), 1)
        self.assertIn("ohlc_inconsistent", audit.observations[0]["quality_flags"])

    def test_blank_volume_is_none_but_zero_volume_remains_zero(self):
        audit = self.audit([market_row(**{"Vol.": ""}), market_row("11/03/2026", **{"Vol.": "0"})])
        self.assertIsNone(audit.observations[0]["volume"])
        self.assertEqual(audit.observations[1]["volume"], "0")
        self.assertIn("missing_volume", audit.observations[0]["quality_flags"])

    def test_numeric_normalization_preserves_decimal_precision(self):
        audit = self.audit([market_row(**{"Vol.": "2.90M"})])
        row = audit.observations[0]
        self.assertEqual(row["price"], "1234.5")
        self.assertEqual(row["volume"], "2900000.00")
        self.assertEqual(row["change_percent"], "1.25")

    def test_invalid_optional_numbers_are_flagged_without_fabricating_values(self):
        audit = self.audit([market_row(**{"Vol.": "wrong", "Change %": "missing"})])
        self.assertEqual(len(audit.observations), 1)
        row = audit.observations[0]
        self.assertIsNone(row["volume"])
        self.assertIsNone(row["change_percent"])
        self.assertIn("invalid_volume", row["quality_flags"])
        self.assertIn("invalid_change_percent", row["quality_flags"])

    def test_invalid_date_and_row_width_are_errors(self):
        audit = self.audit([market_row("11/31/2026"), market_row()])
        self.assertTrue(audit.has_errors)
        self.assertEqual(audit.exclusions[0]["reasons"], ["invalid_date"])
        path = self.root / "ragged.csv"
        path.write_text(",".join(REQUIRED_COLUMNS) + "\n11/02/2026,1234\n", encoding="utf-8")
        audit = audit_market_csv(path, "P1", as_of=AS_OF)
        self.assertTrue(audit.has_errors)
        self.assertEqual(audit.exclusions[0]["reasons"], ["invalid_row_width"])

    def test_missing_or_duplicate_columns_fail_schema(self):
        for header in ["Date,Price", "Date,Price,Open,High,Low,Vol.,Change %,Price"]:
            with self.subTest(header=header):
                path = self.root / "schema.csv"
                path.write_text(header + "\n", encoding="utf-8")
                audit = audit_market_csv(path, "P1", as_of=AS_OF)
                self.assertTrue(audit.has_errors)
                self.assertFalse(audit.read_complete)
                self.assertIn("invalid_schema", [issue["code"] for issue in audit.issues])

    def test_broken_csv_reports_incomplete_read(self):
        path = self.root / "broken.csv"
        path.write_text(",".join(REQUIRED_COLUMNS) + '\n"unclosed', encoding="utf-8")
        audit = audit_market_csv(path, "P1", as_of=AS_OF)
        self.assertTrue(audit.has_errors)
        self.assertFalse(audit.read_complete)
        self.assertIn("csv_format_error", [issue["code"] for issue in audit.issues])

    def test_empty_or_nonexistent_history_fails(self):
        audit = self.audit([])
        self.assertTrue(audit.has_errors)
        missing = audit_market_csv(self.root / "missing.csv", "P1", as_of=AS_OF)
        self.assertTrue(missing.has_errors)
        self.assertNotIn("sha256", missing.source)

    def test_gaps_are_reported_without_zero_filling(self):
        audit = self.audit([market_row("11/01/2026"), market_row("11/03/2026")], "P2")
        self.assertEqual(audit.missing_candidate_dates, ["2026-11-02"])
        self.assertEqual(len(audit.observations), 2)
        p1 = self.audit([market_row("10/30/2026"), market_row("11/02/2026")])
        self.assertEqual(p1.missing_candidate_dates, [])

    def test_original_bytes_and_source_lines_are_preserved(self):
        path = self.write_csv([market_row("11/03/2026"), market_row("11/02/2026")])
        before = path.read_bytes()
        audit = audit_market_csv(path, "P1", as_of=AS_OF)
        self.assertEqual(audit.source["sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([(r["date"], r["source_line"]) for r in audit.observations], [("2026-11-02", 3), ("2026-11-03", 2)])

    def test_holiday_list_is_explicit_and_does_not_certify_coverage(self):
        path = self.root / "holidays.txt"
        path.write_text("# dates\n2026-11-02\n\n2026-11-02\n", encoding="utf-8")
        days, info = read_holidays(path)
        self.assertEqual(days, frozenset({date(2026, 11, 2)}))
        self.assertIn("unverified", info["status"])
        path.write_text("2026-02-30\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            read_holidays(path)


class CliTests(MarketFixtures):
    def run_cli(self, p1, p2, *, as_of=AS_OF):
        endgame = self.root / "endgame_date"
        endgame.write_text("2026-12-04", encoding="utf-8")
        return subprocess.run([
            sys.executable, "-B", str(ROOT / "IOG.py"),
            "--as-of", as_of, "--p1-csv", str(p1), "--p2-csv", str(p2),
            "--endgame-file", str(endgame), "--output-root", str(self.root / "outputs"),
        ], cwd=self.root, text=True, capture_output=True, check=False)

    def test_cli_writes_two_files_and_keeps_repeated_runs(self):
        p1 = self.write_csv([market_row("11/03/2026"), market_row("11/04/2026")], "p1.csv")
        p2 = self.write_csv([market_row("11/03/2026")], "p2.csv")
        original = {p: p.read_bytes() for p in [p1, p2]}
        for _ in range(2):
            result = self.run_cli(p1, p2)
            self.assertEqual(result.returncode, 0, result.stderr)
        folders = sorted((self.root / "outputs").iterdir())
        self.assertEqual(len(folders), 2)
        for folder in folders:
            self.assertEqual({p.name for p in folder.iterdir()}, {"input_audit.json", "input_exclusions.csv"})
            report = json.loads((folder / "input_audit.json").read_text())
            self.assertEqual(report["status"], "needs_review")
            self.assertEqual(report["operating_mode"], "manual")
            self.assertNotIn("round_id", report["context"])
            self.assertFalse(report["forecast_ready"])
            self.assertEqual(report["context"]["plan_start"], "2026-11-08")
            with (folder / "input_exclusions.csv").open(encoding="utf-8-sig", newline="") as handle:
                exclusions = list(csv.DictReader(handle))
            self.assertEqual(len(exclusions), 1)
            self.assertEqual(exclusions[0]["reasons"], "as_of_date_close_unconfirmed")
        for path, raw in original.items():
            self.assertEqual(path.read_bytes(), raw)

    def test_data_error_writes_failed_audit_and_exits_one(self):
        p1 = self.root / "p1.csv"
        p1.write_text("Date,Price\n", encoding="utf-8")
        p2 = self.write_csv([market_row()], "p2.csv")
        result = self.run_cli(p1, p2)
        self.assertEqual(result.returncode, 1, result.stderr)
        folder = next((self.root / "outputs").iterdir())
        report = json.loads((folder / "input_audit.json").read_text())
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["products"]["P2"]["counts"]["retained_rows"], 1)

    def test_invalid_context_exits_two_before_output_creation(self):
        p1 = self.write_csv([market_row()], "p1.csv")
        p2 = self.write_csv([market_row()], "p2.csv")
        result = self.run_cli(p1, p2, as_of="2026-11-04")
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.root / "outputs").exists())

    def test_existing_result_is_not_overwritten(self):
        output = self.root / "outputs"
        previous = output / "existing"
        previous.mkdir(parents=True)
        sentinel = previous / "keep.txt"
        sentinel.write_text("original", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            save_audit({}, [], output, "existing")
        self.assertEqual(sentinel.read_text(), "original")


if __name__ == "__main__":
    unittest.main()
