"""Integration checks use temporary SQLite databases and a recording provider."""

import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import mailer

UTC = timezone.utc
START = datetime(2026, 11, 26, 10, tzinfo=UTC)
ITEM = dict(
    id="source-1",
    version="a",
    title="Example award",
    text="Source summary",
    deadline="2026-12-15T16:00:00+00:00",
)


class MailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "local.sqlite"
        self.clock = patch.object(mailer, "_now", return_value=START).start()
        self.addCleanup(patch.stopall)
        self.env = patch.dict(
            os.environ,
            {"RESEND_API_KEY": "mock-only", "RESEND_FROM": "sender@example.invalid"},
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.sent = []

    def record(self, content, key):
        self.sent.append((content, key))
        return "provider-receipt"

    def enable(self, **extra):
        return mailer.configure(
            self.db,
            "profile",
            dict(
                recipient="recipient@example.invalid",
                action="enable",
                frequency="daily",
                **extra,
            ),
        )

    def run_at(self, when, items=(ITEM,), sender=None):
        self.clock.return_value = when
        mailer.tick(
            self.db, lambda profile, prefs: items, now=when, send=sender or self.record
        )

    def test_never_enables_without_explicit_action_and_configuration(self):
        with patch.dict(os.environ, {"RESEND_API_KEY": ""}):
            self.assertEqual(
                mailer.settings(self.db, "p")["status"], "Email delivery not configured"
            )
            with self.assertRaisesRegex(ValueError, "not configured"):
                self.enable()
        config = mailer.configure(
            self.db, "profile", {"recipient": "to@example.invalid"}
        )
        self.assertIsNone(config["next_run"])
        self.assertEqual(config["frequency"], "weekly")
        with self.assertRaisesRegex(ValueError, "timezone"):
            mailer.configure(self.db, "profile", {"timezone": "../etc/passwd"})
        config = self.enable()
        self.assertEqual(config["state"], "enabled")
        with patch.dict(os.environ, {"RESEND_API_KEY": ""}):
            self.run_at(START + timedelta(days=1))
        self.assertEqual(mailer.settings(self.db, "profile")["state"], "disabled")

    def test_missed_runs_coalesce_and_persist_after_restart(self):
        original = self.enable()
        self.assertEqual(original["next_run"], "2026-11-27T09:00:00+00:00")
        with sqlite3.connect(self.db) as con:
            self.assertEqual(
                con.execute("select count(*) from mail_schedule").fetchone()[0], 1
            )
        late = START + timedelta(days=8)
        self.run_at(late)
        self.run_at(late)
        self.assertEqual(len(self.sent), 1)
        status = mailer.settings(self.db, "profile")
        self.assertEqual(status["next_run"], "2026-12-05T09:00:00+00:00")
        self.assertTrue(status["background_active"])
        self.assertEqual(status["history"][0]["outcome"], "Provider accepted")
        self.run_at(late + timedelta(days=1))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(
            mailer.settings(self.db, "profile")["history"][0]["outcome"], "Skipped"
        )

    def test_previews_material_updates_reminders_and_limits(self):
        self.enable(mode="new", reminders=True, max_items=1)
        due = START + timedelta(days=1)
        self.run_at(due)
        self.assertEqual(
            mailer.preview(self.db, "profile", [dict(ITEM, version="b")])["items"], []
        )
        mailer.configure(self.db, "profile", {"mode": "new_updated"})
        self.run_at(due + timedelta(days=1), [dict(ITEM, version="b")])
        self.assertIn("Updated |", self.sent[-1][0]["text"])
        self.run_at(datetime(2026, 12, 10, 10, tzinfo=UTC), [dict(ITEM, version="b")])
        self.assertIn("Deadline within 7 days", self.sent[-1][0]["text"])
        self.run_at(datetime(2026, 12, 11, 10, tzinfo=UTC), [dict(ITEM, version="b")])
        self.assertEqual(len(self.sent), 3)
        self.assertFalse(
            mailer.preview(
                self.db,
                "profile",
                [dict(ITEM, id="past", deadline="2026-12-11T09:00:00Z")],
            )["items"]
        )

    def test_weekly_first_seen_window_and_no_repeat(self):
        mailer.configure(
            self.db,
            "profile",
            {
                "frequency": "weekly",
                "recipient": "recipient@example.invalid",
                "action": "enable",
            },
        )
        due = datetime(2026, 11, 30, 9, tzinfo=UTC)
        self.clock.return_value = due
        fresh = dict(ITEM, first_seen=(due - timedelta(days=7)).isoformat())
        stale = dict(
            fresh,
            id="stale",
            first_seen=(due - timedelta(days=7, seconds=1)).isoformat(),
        )
        items = [stale, dict(ITEM, id="legacy"), fresh]
        self.assertEqual(
            [e["id"] for e in mailer.preview(self.db, "profile", items)["items"]],
            [ITEM["id"]],
        )
        self.run_at(due, items)
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(
            mailer.preview(self.db, "profile", [dict(fresh, version="changed")])[
                "items"
            ]
        )
        self.run_at(due + timedelta(days=7), items)
        self.assertEqual(len(self.sent), 1)

    def test_uncertain_ack_retries_same_envelope_and_key(self):
        self.enable()
        due = START + timedelta(days=1)

        def uncertain(payload, key):
            self.record(payload, key)
            raise mailer.DeliveryError("Simulated disconnect")

        self.run_at(due, sender=uncertain)
        self.assertIn(
            "retry", mailer.settings(self.db, "profile")["history"][0]["outcome"]
        )
        self.run_at(due + timedelta(seconds=30))
        self.assertEqual(len(self.sent), 1)
        self.run_at(due + timedelta(minutes=3))
        self.assertEqual(self.sent[0], self.sent[1])
        self.run_at(due + timedelta(minutes=4))
        self.assertEqual(len(self.sent), 2)

    def test_uncertain_after_provider_window_never_retried(self):
        self.enable()
        due = START + timedelta(days=1)

        def uncertain(payload, key):
            self.record(payload, key)
            raise mailer.DeliveryError("Simulated ambiguity")

        self.run_at(due, sender=uncertain)
        self.run_at(due + timedelta(days=3))
        self.assertEqual(len(self.sent), 1)
        self.assertIn(
            "Unconfirmed",
            [h["outcome"] for h in mailer.settings(self.db, "profile")["history"]],
        )

    def test_recovery_of_unattempted_job_refreshes_old_snapshot(self):
        self.enable()
        due = START + timedelta(days=1)
        with patch.object(mailer, "_deliver"):
            self.run_at(due)
        self.run_at(due + timedelta(days=4), [dict(ITEM, title="Revised title")])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Revised title", self.sent[0][0]["text"])

    def test_pause_resume_disable_manual(self):
        self.enable()
        for action in ("pause", "resume", "disable"):
            config = mailer.configure(self.db, "profile", {"action": action})
            self.assertEqual(
                config["state"],
                {"pause": "paused", "resume": "enabled", "disable": "disabled"}[action],
            )
        self.enable()
        cfg = mailer.configure(self.db, "profile", {"frequency": "manual"})
        self.assertIsNone(cfg["next_run"])
        self.run_at(START + timedelta(days=1))
        self.assertFalse(self.sent)

    def test_test_email_requires_recipient_and_records_ack(self):
        with self.assertRaisesRegex(ValueError, "recipient"):
            mailer.test_email(self.db, "profile")
        mailer.configure(self.db, "profile", {"recipient": "chosen@example.invalid"})
        with patch.object(mailer, "_resend", self.record):
            cfg = mailer.test_email(self.db, "profile")
            self.assertEqual(cfg["state"], "disabled")
            self.assertEqual(self.sent[0][0]["to"], ["chosen@example.invalid"])
            self.assertEqual(self.sent[0][0]["text"], mailer.TEST_TEXT)
            with self.assertRaisesRegex(ValueError, "recent test"):
                mailer.test_email(self.db, "profile")

    def test_concurrent_workers_claim_one_envelope(self):
        self.enable()
        due = START + timedelta(days=1)
        both_ready = Barrier(2)

        def matches(pid, prefs):
            both_ready.wait(timeout=4)
            return [ITEM]

        def run():
            mailer.tick(self.db, matches, now=due, send=self.record)

        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(run) for _ in range(2)]
            for task in tasks:
                task.result()
        self.assertEqual(len(self.sent), 1)

    def test_filtering_precedes_profile_digest_limit(self):
        self.enable()
        self.run_at(START + timedelta(days=1))
        following = dict(ITEM, id="second", title="Second call")
        another = dict(ITEM, id="third", title="Third call")
        result = mailer.preview(self.db, "profile", [ITEM, following, another], limit=1)
        self.assertEqual([e["id"] for e in result["items"]], ["second"])

    def test_rejection_after_uncertain_receipt_does_not_duplicate(self):
        self.enable()
        due = START + timedelta(days=1)

        def uncertain(payload, key):
            self.record(payload, key)
            raise mailer.DeliveryError("Simulated disconnect")

        def rejected(payload, key):
            self.record(payload, key)
            raise mailer.DeliveryError("Invalid key", permanent=True)

        self.run_at(due, sender=uncertain)
        self.run_at(due + timedelta(minutes=5), sender=rejected)
        self.run_at(due + timedelta(days=1))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[0], self.sent[1])

    def test_calendar_dst_fortnight_and_short_month(self):
        anchor = date(2026, 3, 16)
        p = dict(mailer.DEFAULTS, frequency="daily", time="01:30")
        result = mailer.next_run(p, datetime(2026, 3, 28, 23, tzinfo=UTC), anchor)
        self.assertEqual(
            result, "2026-03-29T01:00:00+00:00"
        )  # 02:00 BST, first valid minute
        result = mailer.next_run(p, datetime(2026, 10, 24, 23, tzinfo=UTC), anchor)
        self.assertEqual(result, "2026-10-25T00:30:00+00:00")  # first 01:30
        result = mailer.next_run(p, datetime.fromisoformat(result), anchor)
        self.assertEqual(result, "2026-10-26T01:30:00+00:00")
        p.update(frequency="fortnightly", time="09:00", day=0)
        result = mailer.next_run(p, datetime(2026, 4, 2, tzinfo=UTC), anchor)
        self.assertEqual(result, "2026-04-13T08:00:00+00:00")
        p.update(frequency="monthly", month_day=31)
        self.assertEqual(
            mailer.next_run(p, datetime(2027, 2, 1, tzinfo=UTC), anchor),
            "2027-02-28T09:00:00+00:00",
        )


if __name__ == "__main__":
    unittest.main()
