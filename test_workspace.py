import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import app
import store


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        data = Path(self.tmp.name)
        for key, val in [("DATA", data), ("DB", data / "db")]:
            p = patch.object(store, key, val)
            p.start()
            self.addCleanup(p.stop)
        store.initialize()

    def test_filter_comparability(self):
        profile = store.DEFAULT | dict(min_amount="300000", max_amount="400000")
        call = dict(
            funder="ESRC",
            amount=1600000,
            amount_min=240000,
            basis="total",
            currency="GBP",
            type="Project",
        )
        self.assertTrue(store.matches(call, profile))
        for fields in [
            dict(currency="USD"),
            dict(basis="annual"),
            dict(basis="programme"),
            dict(amount=None),
            dict(amount_min=500000),
        ]:
            self.assertFalse(store.matches(call | fields, profile))
        self.assertFalse(store.matches(call, profile | dict(duration_min="12")))
        self.assertFalse(store.matches(call, profile | dict(prep_days="10")))

    def test_deadline_instant(self):
        call = dict(status="Open", deadline="2026-07-15T16:00:00+01:00")
        self.assertEqual(
            store.deadline_status(
                call, datetime.fromisoformat("2026-07-15T14:59:59+00:00")
            ),
            "Open",
        )
        self.assertEqual(
            store.deadline_status(
                call, datetime.fromisoformat("2026-07-15T15:00:00+00:00")
            ),
            "Closed",
        )

    def test_profiles_pasted_calls_and_examples(self):
        pid = store.save_profile(None, store.SAMPLE)
        data = dict(
            pid=pid, title="Cognition study", summary="Working memory", eligibility=""
        )
        cid = app.route("add-call", data)["id"]
        detail = app.route("detail", dict(pid=pid, cid=cid))
        self.assertEqual(
            detail["assessment"]["eligibility"], "Insufficient information"
        )
        with self.assertRaises(ValueError):
            app.route("detail", dict(pid="first", cid=cid))
        frozen = store.results(pid, "example")
        store.save_profile(
            pid,
            store.DEFAULT | {"name": "Another background", "interests": "Archaeology"},
        )
        self.assertEqual(frozen, store.results(pid, "example"))
        self.assertEqual(store.profile(pid)["interests"], "Archaeology")

    def test_material_changes_dedupe_and_failure_cache(self):
        c = store.funding.load_examples()[1]
        for call, outcome in [
            (c, "New"),
            (c, "Unchanged"),
            (c | dict(amount_min=300000), "Updated"),
        ]:
            with patch.object(
                store.discovery,
                "retrieve",
                return_value=[(("UKRI", "standard", ""), [call], "")],
            ):
                store.refresh(cooldown=0)
            self.assertEqual(store.get_calls("live")[0]["change"], outcome)
        with patch.object(
            store.discovery,
            "retrieve",
            return_value=[(("UKRI", "standard", ""), [], "Source unavailable")],
        ):
            store.refresh(cooldown=0)
        self.assertEqual(len(store.get_calls("live")), 1)
        source = app.app_state()["sources"][0]
        self.assertEqual(source["error"], "Source unavailable")
        self.assertTrue(source["ok"])

    def test_discovery_date_survives_refresh_and_legacy_dates_stay_unknown(self):
        with store.connection() as db:
            db.execute("INSERT INTO calls VALUES ('old','{}','','New','UKRI')")
            db.execute("DROP TABLE discovery_dates")
        store.initialize()
        with store.connection() as db:
            for cid in ("old", "fresh"):
                db.execute(
                    "INSERT OR REPLACE INTO calls VALUES (?,'{}','','New','UKRI')",
                    (cid,),
                )
            dates = dict(db.execute("SELECT cid,first_seen FROM discovery_dates"))
            self.assertIsNone(dates["old"])
            self.assertIsNotNone(dates["fresh"])
            db.execute(
                "UPDATE discovery_dates SET first_seen='2026-01-01T00:00:00+00:00' WHERE cid='fresh'"
            )
            db.execute(
                "INSERT OR REPLACE INTO calls VALUES ('fresh','{}','','Unchanged','UKRI')"
            )
            self.assertEqual(
                db.execute(
                    "SELECT first_seen FROM discovery_dates WHERE cid='fresh'"
                ).fetchone()[0],
                "2026-01-01T00:00:00+00:00",
            )

    def test_priority_ranking_changes_with_profile(self):
        pid = store.save_profile(
            None, store.DEFAULT | {"priority_topics": "working memory, attention"}
        )
        for title in ["Ageing", "Working memory", "Attention and working memory"]:
            app.route(
                "add-call", dict(pid=pid, title=title, summary=title, eligibility="")
            )
        ordered = store.results(pid, "live")
        self.assertEqual(ordered[0]["title"], "Attention and working memory")
        self.assertIn("working memory", ordered[0]["ranking"]["reason"])
        store.save_profile(pid, store.profile(pid) | {"priority_topics": "ageing"})
        self.assertEqual(store.results(pid, "live")[0]["title"], "Ageing")

    def test_local_clear_requires_confirmation(self):
        store.save_profile(None, store.SAMPLE)
        with self.assertRaises(ValueError):
            app.route("clear", {"pid": "first", "confirmation": "no"})
        self.assertEqual(len(app.app_state()["profiles"]), 2)
        self.assertEqual(
            len(
                app.route("clear", {"pid": "first", "confirmation": "CLEAR"})[
                    "profiles"
                ]
            ),
            1,
        )


if __name__ == "__main__":
    unittest.main()
