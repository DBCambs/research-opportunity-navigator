"""Scope boundaries are functional search controls, including in cached results and email."""

import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import discovery
import publishers
import funding
import store
import uk_host


class ScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key, path in [
            ("DATA", Path(tmp.name)),
            ("DB", Path(tmp.name) / "test.sqlite3"),
        ]:
            ctx = patch.object(store, key, path)
            ctx.start()
            self.addCleanup(ctx.stop)
        store.initialize()
        self.retrieved = []
        self.calls = {}
        for name in discovery.CATALOG:
            c = funding.load_examples()[0] | dict(
                id=name + "-call",
                source=name,
                funder=name,
                url="https://example.org/" + str(len(self.calls)),
                checked=store.now(),
            )
            self.calls[name] = c

        def fake(scopes):
            self.retrieved.extend(scopes)
            for scope in scopes:
                yield scope, [self.calls[scope[0]]], ""

        mock = patch.object(discovery, "retrieve", side_effect=fake)
        mock.start()
        self.addCleanup(mock.stop)

    def test_uk_host_filter_persists_and_applies_to_digest(self):
        self.calls["UKRI"]["eligibility"] = "UK universities may lead the application."
        pid = store.save_profile(
            None,
            store.SAMPLE
            | {"search_sources": ["UKRI", "Wellcome"], "uk_host_role": uk_host.LEAD},
        )
        store.refresh(pid=pid)
        for item in [store.results(pid, "live"), store.digest_items(pid)]:
            self.assertEqual([c["id"] for c in item], ["UKRI-call"])
        self.assertEqual(store.profile(pid)["uk_host_role"], uk_host.LEAD)

    def test_role_evidence_and_uncertainty(self):
        for wording, role in [
            ("Administering organisation location: UK.", uk_host.LEAD),
            ("UK institutions can participate as partners only.", uk_host.PARTNER),
            ("UK universities cannot participate.", uk_host.EXCLUDED),
            ("UK institutions may participate.", uk_host.UNKNOWN),
            ("The lead applicant must be based in the UK.", uk_host.UNKNOWN),
            (
                "UK universities may lead a project unless the partner is overseas.",
                uk_host.UNKNOWN,
            ),
            (
                "UK universities may lead a project. UK universities can participate as partners only.",
                uk_host.UNKNOWN,
            ),
        ]:
            with self.subTest(wording=wording):
                result = uk_host.assess({"eligibility": wording})
                self.assertEqual(result["role"], role)
                if role != uk_host.UNKNOWN:
                    self.assertEqual(result["quote"], wording)
        self.assertEqual(
            uk_host.assess(
                {"lead": True, "eligibility": "UK universities may lead projects."}
            )["role"],
            uk_host.UNKNOWN,
        )

    def test_public_charity_scheme_links(self):
        html = b'<a href="/grants/pilot-award/">Pilot Award</a><a href="/grants/pilot-award/">Learn more</a><a href="https://example.org/grants/test/">Example</a>'
        records = publishers.charity_directory("Alzheimer’s Research UK", html, 10)
        self.assertEqual([r["title"] for r in records], ["Pilot Award"])
        self.assertTrue(records[0]["lead"])
        self.assertEqual(records[0]["status"], "Uncertain")

    def test_profile_sources_scope_cache_and_digest(self):
        p = store.SAMPLE | {"search_sources": ["UKRI"], "portal_query": "cognition"}
        pid = store.save_profile(None, p)
        store.refresh(pid=pid)
        self.assertEqual(self.retrieved, [("UKRI", "standard", "")])
        sid = store.save_profile(
            None, p | {"search_sources": ["Leverhulme Trust", "Grants.gov"]}
        )
        store.refresh(pid=sid)
        self.assertEqual(
            self.retrieved[-2:],
            [
                ("Leverhulme Trust", "standard", ""),
                ("Grants.gov", "standard", "cognition"),
            ],
        )
        self.assertEqual({c["source"] for c in store.results(pid, "live")}, {"UKRI"})
        self.assertEqual(
            {c["id"] for c in store.digest_items(sid)},
            {"Leverhulme Trust-call", "Grants.gov-call"},
        )
        self.assertEqual(
            {r["source"] for r in store.coverage(store.profile(pid))}, {"UKRI"}
        )
        app.route(
            "coverage",
            {
                "pid": pid,
                "settings": {
                    "search_sources": ["UKRI", "Grants.gov"],
                    "portal_query": "memory",
                },
            },
        )
        store.refresh(pid=pid)
        self.assertEqual(self.retrieved[-1], ("Grants.gov", "standard", "memory"))
        self.assertEqual(len(self.retrieved), 4)
        app.route(
            "coverage",
            {
                "pid": pid,
                "settings": {"search_sources": ["UKRI"], "search_depth": "deep"},
            },
        )
        self.assertEqual(store.results(pid, "live"), [])
        store.refresh(pid=pid)
        self.assertEqual(self.retrieved[-1], ("UKRI", "deep", ""))

    def test_legacy_profile_export_and_selected_empty(self):
        with store.connection() as db:
            db.execute(
                "UPDATE profiles SET body=? WHERE id='first'",
                ('{"name":"Earlier profile"}',),
            )
        p = store.profile("first")
        self.assertEqual(p["search_sources"], list(discovery.CATALOG))
        self.assertEqual(
            store.valid_profile(p)["search_sources"], list(discovery.CATALOG)
        )
        for invalid in (
            {"search_sources": []},
            {"search_sources": ["Invented"]},
            {"search_depth": "unchecked"},
        ):
            with self.assertRaises(ValueError):
                discovery.validate(invalid)

    def test_successful_empty_result_replaces_old_scope_only(self):
        pid = store.save_profile(None, store.SAMPLE | {"search_sources": ["UKRI"]})
        store.refresh(pid=pid)
        with patch.object(
            discovery, "retrieve", return_value=[(("UKRI", "standard", ""), [], "")]
        ):
            store.refresh(cooldown=0, pid=pid)
        self.assertEqual(store.results(pid, "live"), [])
        self.assertEqual(
            store.find_call("live", "UKRI-call", pid)["title"],
            self.calls["UKRI"]["title"],
        )


class FeedTests(unittest.TestCase):
    feed = "https://example.org/grants.xml"

    def test_rss_and_atom_leads_and_safe_links(self):
        xml = b"<rss><channel><item><title>Scheme</title><link>https://example.org/call</link><description>Published 2026-01-01</description></item><item><title>Skip</title><link>file:///local</link></item></channel></rss>"
        (record,) = publishers.parse(self.feed, xml, 10)
        self.assertEqual(record["status"], "Uncertain")
        self.assertIsNone(record["deadline"])
        self.assertTrue(record["lead"])
        atom = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Grant</title><link href="/grant"/><summary>Open science</summary></entry></feed>'
        self.assertEqual(
            publishers.parse(self.feed, atom, 10)[0]["url"], "https://example.org/grant"
        )

    def test_directory_leads_are_distinct_from_verified_calls(self):
        html = b'<html><main><nav><a href="/a">Archive grants</a></nav><ul><li><a href="/scheme">Research Fellowship</a><p>Working memory</p></li><li><a href="https://different.org/x">External grants</a></li></ul></main></html>'
        with patch.object(publishers, "download", return_value=html):
            _, records, error = publishers.fetch(publishers.PREFIX + self.feed, "quick")
        self.assertFalse(error)
        (item,) = records
        self.assertEqual(
            (item["status"], item["deadline"], item["lead_kind"]),
            ("Uncertain", None, "Directory lead"),
        )
        self.assertEqual(item["url"], "https://example.org/scheme")

    def test_invalid_feed_destinations_and_unsafe_xml(self):
        for u in (
            "https://localhost/x",
            "http://a.edu/x",
            "https://127.0.0.1/feed",
            "https://user:password@example.org/feed",
        ):
            with self.assertRaises(ValueError):
                publishers.public_url(u)
        with patch(
            "socket.getaddrinfo",
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
            ],
        ):
            with self.assertRaises(ValueError):
                publishers.download(self.feed)
        with patch.object(publishers, "download", return_value=b"<!DOCTYPE x><rss/>"):
            self.assertTrue(publishers.fetch(publishers.PREFIX + self.feed, "quick")[2])
