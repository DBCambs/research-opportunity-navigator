"""Offline regression checks for funder HTML assumptions. No account or network required."""

import unittest

from bs4 import BeautifulSoup

from funding import _ukri, fetch_url, load_examples, source_for_url, UKRI


def ukri_fixture(rows):
    summary = "".join(
        f"<div><dt>{key}:</dt><dd>{value}</dd></div>" for key, value in rows
    )
    return BeautifulSoup(
        "<main><h1>Funding opportunity: Memory project</h1><dl class='opportunity__summary'>"
        + summary
        + "</dl><div class='single-opportunity__entry-content'><div class='description'>"
        "<p>Support for a research project.</p></div></div></main>",
        "html.parser",
    )


class FundingTest(unittest.TestCase):
    def test_old_open_badge_and_british_summer_time(self):
        soup = ukri_fixture(
            [
                ("Opportunity status", "Open"),
                (
                    "Closing date",
                    "<time datetime='2020-07-30T16:00:00'>30 July 2020 4:00pm UK time</time>",
                ),
            ]
        )
        result = _ukri(UKRI + "sample/", soup)
        self.assertEqual(result["status"], "Closed")
        self.assertEqual(result["deadline"], "2020-07-30T16:00:00+01:00")

    def test_programme_budget_and_unknown_deadline(self):
        call = _ukri(
            UKRI + "sample/",
            ukri_fixture(
                [
                    ("Opportunity status", "Open"),
                    ("Total fund", "£3,000,000"),
                    ("Closing date", "To be confirmed"),
                ]
            ),
        )
        self.assertEqual(call["basis"], "programme")
        self.assertIsNone(call["deadline"])
        self.assertEqual(call["deadline_note"], "To be confirmed")
        self.assertEqual(call["eligibility"], "")

    def test_explicit_no_deadline(self):
        call = _ukri(
            UKRI + "sample/",
            ukri_fixture(
                [
                    ("Opportunity status", "Open"),
                    ("Closing date", "Open - no closing date"),
                ]
            ),
        )
        self.assertEqual(call["status"], "Rolling")

    def test_funder_pages_only(self):
        for url in (
            "http://127.0.0.1/",
            "https://wellcome.org.evil.test/grants/a",
            "https://wellcome.org@localhost/research-funding/schemes/grant",
            "https://www.ukri.org/opportunity/../",
            UKRI + "scheme/?redirect=1",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                fetch_url(url)
        for row in load_examples():
            self.assertEqual(source_for_url(row["url"]), row["source"])

    def test_missing_page_structure_fails_explicitly(self):
        with self.assertRaisesRegex(ValueError, "structure changed"):
            _ukri(UKRI + "sample/", BeautifulSoup("<h1>Consent</h1>", "html.parser"))


if __name__ == "__main__":
    unittest.main()
