"""Offline regression checks for funder HTML assumptions. No account or network required."""

import unittest
from unittest.mock import patch

import funding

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

    def test_ukri_depth_follows_only_numbered_directory_and_keeps_partial_results(self):
        urls = [UKRI + f"test-{i}/" for i in range(12)]

        def page(i, more):
            links = "".join(
                f'<a class="ukri-funding-opp__link" href="{url}">Call</a>' for url in i
            )
            next_link = (
                '<a class="next page-numbers" href="//example.net">Next</a>'
                if more
                else ""
            )
            return BeautifulSoup(links + next_link, "html.parser")

        with patch(
            "funding._page", side_effect=[page(urls[:10], True), page(urls[10:], False)]
        ) as get:
            found, errors = funding._ukri_urls(12)
        self.assertEqual(list(found), urls)
        self.assertEqual(errors, [])
        self.assertEqual(
            get.call_args_list[-1].args[0], UKRI + "page/2/?filter_status%5B0%5D=open"
        )
        with patch(
            "funding._page",
            side_effect=[page(urls[:10], True), ValueError("unavailable")],
        ):
            found, errors = funding._ukri_urls(12)
        self.assertEqual(len(found), 10)
        self.assertIn("page 2", errors[0])

    def test_wellcome_dynamic_schemes_and_partner_dates(self):
        soup = BeautifulSoup(
            '<article class="c-text-card--scheme"><h3><a href="/research-funding/schemes/new-call">New call</a></h3><span class="c-text-card__status">Closed to applications</span></article>',
            "html.parser",
        )
        with patch("funding._page", return_value=soup):
            cards = funding._wellcome_directory(12)
        self.assertEqual(
            cards, {funding.WELLCOME + "new-call": "Closed to applications"}
        )
        record = funding._base(funding.WELLCOME + "new-call", "Wellcome", "New call")
        self.assertEqual(
            funding._directory_status(record, "Deadline: Various dates")["status"],
            "Uncertain",
        )
        self.assertIsNone(record["deadline"])
        self.assertEqual(
            funding._directory_status(record, "Closed to applications")["status"],
            "Closed",
        )

    def test_directory_display_date_is_not_a_funder_deadline(self):
        soup = BeautifulSoup(
            '<ul id="calls-list"><li><a href="https://www.dementiaresearcher.nihr.ac.uk/funding/example/">Example</a><p>Rolling call for health research.</p>31/05/2027<span class="single-funder">Example trust</span></li></ul>',
            "html.parser",
        )
        call = funding._dementia_records(soup, 5)[0]
        self.assertEqual(call["funder"], "Example trust")
        self.assertEqual(call["source"], "Dementia Researcher")
        self.assertEqual(call["status"], "Rolling")
        self.assertIsNone(call["deadline"])
        soup.p.string = "Applications close 14 April 2003."
        call = funding._dementia_records(soup, 5)[0]
        self.assertEqual((call["deadline"], call["status"]), ("2003-04-14", "Closed"))

    def test_gov_programme_and_illustrative_amounts(self):
        html = '<main><li><h2><a href="/grants/example">Example</a></h2><p>You must be a UK researcher. There is no limit on the value of this grant.</p><dl><dt>Who can apply</dt><dd>Non-profit</dd><dt>How much you can get</dt><dd>From £1 to £3,000</dd><dt>Total size of grant scheme</dt><dd>£20 million</dd><dt>Closing date</dt><dd><time datetime="1609459200000">1 January 2021</time></dd></dl></li></main>'
        soup = BeautifulSoup(html, "html.parser")
        limited = funding._gov_record(soup.li, soup.a)
        self.assertIsNone(limited["amount"])
        self.assertEqual(limited["status"], "Closed")
        self.assertIn("You must be a UK researcher", limited["eligibility"])
        soup.p.string = "Independent research for public benefit."
        actual = funding._gov_record(soup.li, soup.a)
        self.assertEqual(
            (
                actual["amount_min"],
                actual["amount"],
                actual["basis"],
                actual["currency"],
            ),
            (1, 3000, "total", "GBP"),
        )


if __name__ == "__main__":
    unittest.main()
