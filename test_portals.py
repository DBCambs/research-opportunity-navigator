import unittest
from unittest.mock import patch

import portals


class InternationalPortalTests(unittest.TestCase):
    def test_eu_multi_deadline_and_no_programme_budget_as_award(self):
        record = portals._eu_record(
            {
                "metadata": {
                    "type": ["1"],
                    "status": ["31094502"],
                    "identifier": ["EX-001"],
                    "title": ["Example topic"],
                    "descriptionByte": ["<p>Study cognition.</p>"],
                    "deadlineDate": [
                        "2023-09-01T00:00:00.000+0000",
                        "2098-02-17T00:00:00.000+0000",
                    ],
                    "topicConditions": [
                        "<h4>Eligible countries</h4><div>See Annex B.</div>"
                    ],
                    "budgetOverview": ['{"budgetYearMap":{"2026":"2000000"}}'],
                }
            }
        )
        self.assertEqual(record["deadline"], "2098-02-17")
        self.assertIn("2023-09-01", record["deadline_note"])
        self.assertIn("Annex B", record["eligibility"])
        self.assertIsNone(record["amount"])
        self.assertEqual(record["summary"], "Study cognition.")
        self.assertEqual(record["url"], portals.EU_TOPIC + "EX-001")

    def test_eu_query_searches_open_topics_and_paginates(self):
        calls = []

        def page(_url, params, files):
            calls.append((params, files))
            n = len(calls)
            hits = [
                {
                    "metadata": {
                        "type": ["1"],
                        "status": ["31094502"],
                        "title": ["Topic"],
                        "identifier": [f"EX-{n}-{i}"],
                    }
                }
                for i in range(20 if n == 1 else 1)
            ]
            return {"totalResults": 21, "results": hits}

        with patch.object(portals, "_post", page):
            _, records, error = portals.fetch(portals.EU, "standard", "cognition")
        self.assertEqual(error, "")
        self.assertEqual(len(records), 21)
        self.assertEqual([p["pageNumber"] for p, _ in calls], [1, 2])
        self.assertTrue(all(p["text"] == "cognition" for p, _ in calls))
        self.assertIn("31094502", calls[0][1]["query"][1])

    def test_us_verifies_synopsis_ceiling_and_eligibility(self):
        hit = {
            "id": "12",
            "oppStatus": "posted",
            "title": "Call",
            "agency": "Federal agency",
            "closeDate": "01/20/2098",
        }
        detail = {
            "id": 12,
            "synopsis": {
                "synopsisDesc": "<p>Research scope.</p>",
                "awardFloor": "2000",
                "awardCeiling": "5000",
                "estimatedFunding": "700000",
                "applicantEligibilityDesc": "Accreditation required.",
                "applicantTypes": [{"description": "Universities"}],
            },
        }
        with patch.object(portals, "_us_data", return_value=detail):
            r, error = portals._us_record(hit)
        self.assertEqual(error, "")
        self.assertEqual(
            (r["amount"], r["currency"], r["basis"]), (5000, "USD", "total")
        )
        self.assertEqual(r["deadline"], "2098-01-20")
        self.assertIn("Accreditation required", r["eligibility"])
        self.assertIn("Universities", r["eligibility"])

    def test_us_failed_detail_preserves_only_verified_listing(self):
        hit = {"id": "13", "oppStatus": "posted", "title": "Opportunity"}
        with patch.object(portals, "_us_data", side_effect=ValueError("HTTP 503")):
            r, error = portals._us_record(hit)
        self.assertEqual(r["title"], "Opportunity")
        self.assertIsNone(r["amount"])
        self.assertEqual(r["eligibility"], "")
        self.assertIn("details unavailable", error)

    def test_zero_results_and_network_errors_are_distinct(self):
        with patch.object(
            portals, "_post", return_value={"results": [], "totalResults": 0}
        ):
            self.assertEqual(portals.fetch(portals.EU, "quick"), (portals.EU, [], ""))
        with patch.object(portals, "_post", side_effect=ValueError("HTTP 429")):
            name, calls, warning = portals.fetch(portals.US, "deep")
        self.assertEqual((name, calls), (portals.US, []))
        self.assertIn("HTTP 429", warning)

    def test_deep_pages_beyond_detail_budget(self):
        offsets, detail_ids = [], []

        def response(method, params):
            if method == "search2":
                offset = params["startRecordNum"]
                offsets.append(offset)
                hits = [
                    {
                        "id": str(i + 100),
                        "oppStatus": "posted",
                        "title": f"Brain study {i}",
                    }
                    for i in range(offset, min(offset + params["rows"], 103))
                ]
                return {"oppHits": hits, "hitCount": 103}
            ident = params["opportunityId"]
            detail_ids.append(ident)
            return {"id": ident, "synopsis": {"synopsisDesc": "A trial."}}

        with patch.object(portals, "_us_data", response):
            _, records, error = portals.fetch(portals.US, "deep", "brain")
        self.assertEqual(error, "")
        self.assertEqual(len(records), 103)
        self.assertEqual(offsets, [0, 100])
        self.assertEqual(len(detail_ids), 40)
        self.assertEqual(records[-1]["detail_level"], "listing")
        self.assertEqual(records[-1]["eligibility"], "")

    def test_listing_merge_keeps_original_verification_and_expires(self):
        now = "2026-11-27T10:00:00+00:00"
        current = {
            "id": "grants-gov-1",
            "source": portals.US,
            "url": portals.US_TOPIC + "1",
            "title": "Grant",
            "funder": "NSF",
            "checked": now,
            "deadline": "2027-11-27",
            "status": "Open",
            "summary": "Listing only.",
            "detail_level": "listing",
        }
        previous = current | {
            "detail_level": "synopsis",
            "summary": "Specific evidence",
            "details_checked": "2026-11-25T10:00:00+00:00",
            "eligibility": "Universities",
        }
        merged = portals.merge_listing(current, previous)
        self.assertEqual(merged["checked"], now)
        self.assertEqual(merged["details_checked"], previous["details_checked"])
        self.assertEqual(merged["summary"], previous["summary"])
        self.assertEqual(merged["detail_level"], "cached synopsis")
        for diff in (
            {"listing_updated": "new"},
            {"deadline": "2027-11-15"},
            {"status": "Closed"},
            {"checked": "2026-12-03T10:00:00+00:00"},
        ):
            self.assertEqual(
                portals.merge_listing(current | diff, previous)["detail_level"],
                "listing",
            )

    def test_on_demand_reads_only_official_synopsis_for_verified_numeric_id(self):
        h = {
            "id": "123",
            "oppStatus": "posted",
            "title": "Listed call",
            "agency": "NSF",
        }
        listing, _ = portals._us_record(h, False)
        with patch.object(
            portals,
            "_us_data",
            return_value={
                "id": 123,
                "ost": "CLOSED",
                "synopsis": {
                    "synopsisDesc": "<p>Real evidence.</p>",
                    "responseDateStr": "2020-08-15-00-00-00",
                },
            },
        ) as lookup:
            enriched = portals.hydrate_us_listing(listing)
            lookup.assert_called_once_with("fetchOpportunity", {"opportunityId": 123})
            self.assertEqual(enriched["status"], "Closed")
            self.assertEqual(enriched["deadline"], "2020-08-15")
            self.assertEqual(enriched["summary"], "Real evidence.")
            self.assertEqual(listing["detail_level"], "listing")
            for fields in (
                {"url": "http://localhost/foo"},
                {"id": "x"},
                {"source": "Pasted locally"},
            ):
                with self.assertRaises(ValueError):
                    portals.hydrate_us_listing(listing | fields)
            self.assertEqual(lookup.call_count, 1)

    def test_eu_project_issued_calls_use_call_identity_and_actual_time(self):
        base = {
            "type": ["8"],
            "status": ["31094502"],
            "identifier": ["PARENT"],
            "callccm2Id": ["987"],
            "ccm2Id": ["123000"],
            "callTitle": ["Research pilot"],
            "title": ["Parent topic"],
            "projectAcronym": ["Example"],
            "description": [
                "<p>Eligible applicants must be universities with accredited status.</p>"
            ],
            "deadlineDate": ["2020-11-27T15:00:00.000+0000"],
        }
        c = portals._eu_record({"metadata": base})
        self.assertEqual(c["id"], "eu-third-party-987")
        self.assertEqual(c["title"], "Research pilot")
        self.assertEqual(c["status"], "Closed")
        self.assertEqual(c["deadline"], "2020-11-27T15:00:00+00:00")
        self.assertIn("accredited", c["eligibility"])
        self.assertTrue(c["url"].endswith("competitive-calls-cs/987"))
