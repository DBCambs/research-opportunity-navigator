"""Regression fixtures for publisher-specific funding status and award semantics."""

import unittest
from unittest.mock import patch
from bs4 import BeautifulSoup

import charities as c


def soup(markup):
    return BeautifulSoup(markup, "html.parser")


class DirectoryTests(unittest.TestCase):
    def test_leverhulme_visible_status_and_first_stage(self):
        rows = """
        <div class="view-schemes-at-a-glance">
        <div class="views-row"><div class="views-field-title"><a href="/research-project-grants">Research Project Grants</a></div>
        <div class="views-field-field-listing-value"><span class="field-content">Up to £500,000</span></div>
        <div>Currently closed</div><div>Outline Applications are welcome at any time; there is no deadline.</div></div>
        <div class="scheme-closed views-row"><div class="views-field-title"><a href="/fellowships">Fellowships</a></div>
        <div class="views-field-field-closing-date"><time datetime="2099-11-01T16:00:00Z">November</time></div></div></div>"""
        rolling, future = c._lever_rows(soup(rows))
        self.assertEqual(
            (rolling["status"], rolling["amount"], rolling["basis"]),
            ("Rolling", 500000, "total"),
        )
        self.assertEqual(future["status"], "Closed")

    def test_template_disagreement_and_unknown_date(self):
        rows = """<li class="fund-card"><a href="/funding-for-research/main-grants">
        <span class="fund-card-tag">Open</span><h3 class="fund-card-title">Research awards</h3></a>
        <ul class="fund-card-meta"><li>Outline application deadline: April 2027</li>
        <li>Up to eight projects, with a total funding budget of over £350,000</li></ul></li>"""
        (call,) = c._nuff_rows(soup(rows))
        self.assertIsNone(call["deadline"])
        self.assertEqual(call["basis"], "programme")
        self.assertIsNone(call["amount"])
        self.assertEqual(call["status"], "Open")

    def test_templeton_subsequent_stage_cannot_reopen_inquiries(self):
        page = soup("""<main><table class="gc-table"><tr><td></td><td>2026 Cycle Dates</td></tr>
        <tr><td>OFI Deadline</td><td>July 15, 2026 | 11:59 PM EDT*</td></tr>
        <tr><td>FP Deadline</td><td>December 4, 2099</td></tr></table>
        The Foundation is not accepting new requests at this time.</main>""")
        call = c._temple_cycle(page)
        self.assertEqual(call["status"], "Closed")
        self.assertEqual(call["deadline"], "2026-07-15T23:59:00-04:00")
        doc = soup("""<main><h1>Funding Competitions</h1><div class="fund-posts fund-previous">
        <div class="post-teaser"><div class="big-title">Closed grant</div>
        <div class="link"><a href="/internal-competiton-fund/archive">More</a></div></div></div></main>""")
        self.assertEqual(c._temple_competitions(doc), [])

    def test_known_links_and_changed_layout(self):
        for url in (
            "https://example.org/funding-for-research/other",
            "http://www.nuffieldfoundation.org/funding-for-research/test",
            "https://www.nuffieldfoundation.org:5050/funding-for-research/test",
            "//127.0.0.1/x",
            "/funding-for-research/test?url=bad",
        ):
            self.assertIsNone(c._safe_link(c.NUFF, url))
        with patch.object(c, "_read", return_value=soup("<h1>Moved</h1>")):
            name, calls, error = c.fetch(c.LEVER, "deep")
            self.assertEqual((name, calls), (c.LEVER, []))
            self.assertIn("unrecognised", error)

    def test_annual_award_basis(self):
        call = c._new(
            c.LEVER, "https://www.leverhulme.ac.uk/research-centres", "Research Centres"
        )
        c._set_money(call, "£1m per year")
        self.assertEqual((call["amount"], call["basis"]), (1000000, "annual"))


if __name__ == "__main__":
    unittest.main()
