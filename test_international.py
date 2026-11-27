import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

import international as nwo


class NWODirectoryTests(unittest.TestCase):
    def test_budget_and_first_deadline(self):
        html = """<article class="view-calls">1 result<div class="card__info"><h3><a href="/en/calls/test">A call</a></h3>
        <p>Research objective</p><ul class="labels"><li><span>Status</span>Open for applications</li>
        <li><span>Budget</span>€5,000,000</li><li><span>Closing date</span>3 February 2027 14:00 hrs.</li>
        <li><span>Closing date for letter of intent</span>1 January 2027 14:00 hrs.</li></ul></div></article>"""
        calls, total, count = nwo._listing(BeautifulSoup(html, "html.parser"))
        self.assertEqual((total, count, calls[0]["status"]), (1, 1, "Open"))
        self.assertEqual((calls[0]["basis"], calls[0]["amount"]), ("programme", None))
        self.assertEqual(calls[0]["deadline"], "2027-01-01")
        self.assertIn("letter of intent", calls[0]["deadline_note"])

    def test_empty_results_and_bad_urls(self):
        with patch.object(
            nwo,
            "_page",
            return_value=BeautifulSoup(
                '<article class="view-calls">0 results</article>', "html.parser"
            ),
        ):
            self.assertEqual(
                nwo.fetch(nwo.SOURCE, "quick", "unmatched"), (nwo.SOURCE, [], "")
            )
        with self.assertRaises(ValueError):
            nwo._page("https://www.nwo.nl.evil.example/en/calls/scheme")
        with self.assertRaises(ValueError):
            nwo._listing(BeautifulSoup("<h1>Unavailable</h1>", "html.parser"))
