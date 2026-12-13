import tempfile
import unittest
from pathlib import Path

import check_urls


HERE = Path(__file__).parent


class CanonicalUrlTests(unittest.TestCase):
    def test_normalizes_case_default_port_and_fragment(self):
        self.assertEqual(
            check_urls.canonical_url(" HTTPS://Example.COM:443/catalog?q=1#section "),
            "https://example.com/catalog?q=1",
        )

    def test_rejects_credentials_and_control_characters(self):
        for value in ("https://user:secret@example.com/", "https://example.com/\nnext"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    check_urls.canonical_url(value)


class CheckUrlsTests(unittest.TestCase):
    def test_sample_csv_reports_expected_migration_issues(self):
        findings, rows_total, rows_valid = check_urls.read_rows(HERE / "sample.csv")

        self.assertEqual((rows_total, rows_valid), (5, 5))
        self.assertEqual([(item.line, item.kind) for item in findings], [(3, "404"), (4, "ЦЕЛЬ"), (5, "ЦЕПОЧКА")])

    def test_invalid_data_does_not_count_as_valid_row(self):
        row = {
            "source_url": "https://old.example/page",
            "expected_final_url": "https://new.example/page",
            "http_status": "200",
            "final_url": "https://new.example/page",
            "redirect_count": "many",
        }

        findings = check_urls.check_row(7, row)

        self.assertEqual([(item.line, item.kind) for item in findings], [(7, "ДАННЫЕ")])
        self.assertIn("redirect_count", findings[0].message)

    def test_duplicate_headers_stop_processing(self):
        csv_text = (
            "source_url,expected_final_url,http_status,final_url,redirect_count,final_url\n"
            "https://old.example/,https://new.example/,200,https://new.example/,0,https://new.example/\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.csv"
            path.write_text(csv_text, encoding="utf-8")
            findings, rows_total, rows_valid = check_urls.read_rows(path)

        self.assertEqual((rows_total, rows_valid), (0, 0))
        self.assertEqual([(item.line, item.kind) for item in findings], [(1, "ФОРМАТ")])
        self.assertIn("повторяются столбцы: final_url", findings[0].message)


if __name__ == "__main__":
    unittest.main()
