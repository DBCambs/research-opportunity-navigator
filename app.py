#!/usr/bin/env python3
"""Loopback-only Research Opportunity Navigator HTTP entry point and worker."""

import argparse
import json
import mimetypes
import os
import secrets
import errno
import uuid
from urllib.request import urlopen
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

CONFIG = Path.home() / ".config/research-opportunity-navigator/config.env"
if CONFIG.is_file():
    for line in CONFIG.read_text().splitlines():
        key, sep, val = line.partition("=")
        if sep and key.strip() in (
            "OPENAI_API_KEY",
            "OPENAI_MODEL",
            "RESEND_API_KEY",
            "RESEND_FROM",
        ):
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))
os.umask(0o077)

import discovery
import portals
import funding
import publishers
import assessment
import mailer
import store

TOKEN = secrets.token_urlsafe(32)
AI_TIMES = deque()
AI_LOCK = threading.Lock()


URL_TIMES = deque()


def limit_requests(history, cap, seconds, message):
    with AI_LOCK:
        while history and time.monotonic() - history[0] > seconds:
            history.popleft()
        if len(history) >= cap:
            raise ValueError(message)
        history.append(time.monotonic())


def app_state():
    with store.connection() as db:
        profiles = {
            r["id"]: json.loads(r["body"])["name"]
            for r in db.execute("SELECT * FROM profiles")
        }
        pid = db.execute("SELECT value FROM workspace WHERE key='active'").fetchone()[0]
    p = store.profile(pid)
    return dict(
        profiles=profiles,
        pid=pid,
        profile=p,
        catalog=discovery.CATALOG,
        uk_host_roles=discovery.uk_host.OPTIONS,
        uk_sources=list(funding.CATALOG)
        + ["Leverhulme Trust", "Nuffield Foundation", "Alzheimer’s Research UK"],
        sources=store.coverage(p),
        ai=bool(os.getenv("OPENAI_API_KEY")),
        sample=store.SAMPLE,
    )


def mark(pid, d):
    origin, cid, kind, state = (d[k] for k in ("origin", "cid", "kind", "state"))
    c = store.find_call(origin, cid, pid)
    if kind not in ("call", "idea0", "idea1", "idea2") or state not in (
        "saved",
        "dismissed",
        "clear",
    ):
        raise ValueError("Invalid saved item.")
    if kind == "call":
        body = c
    else:
        idea = d.get("idea", {})
        keys = (
            "kind",
            "title",
            "question",
            "fit",
            "grounding",
            "method",
            "outputs",
            "missing",
            "uncertainty",
            "next_step",
            "scope",
        )
        if not isinstance(idea, dict) or any(
            not isinstance(idea.get(k), str) or len(idea[k]) > 10000 for k in keys
        ):
            raise ValueError("Invalid idea.")
        body = {k: idea[k] for k in keys} | {
            "call_title": c["title"],
            "url": c["url"],
            "mode": str(d.get("mode", "Local draft"))[:100],
        }
    if state == "clear":
        with store.connection() as db:
            db.execute(
                "DELETE FROM marks WHERE pid=? AND origin=? AND cid=? AND kind=?",
                (pid, origin, cid, kind),
            )
    else:
        with store.connection() as db:
            db.execute(
                "INSERT OR REPLACE INTO marks VALUES (?,?,?,?,?,?)",
                (pid, origin, cid, kind, state, json.dumps(body)),
            )
    return {"marks": store.marks(pid)}


def route(action, d):
    if action == "state":
        return app_state()
    if action == "profile":
        pid = store.save_profile(d.get("pid"), d.get("profile"))
        return app_state()
    pid = d.get("pid", "")
    p = store.profile(pid)
    origin = d.get("origin", "live")
    if action == "switch":
        with store.connection() as db:
            db.execute("INSERT OR REPLACE INTO workspace VALUES ('active',?)", (pid,))
        return app_state()
    if action == "results":
        return dict(
            calls=store.results(pid, origin, d.get("closed") is True),
            marks=store.marks(pid),
        )
    if action == "uk-host-role":
        role = d.get("role")
        if role not in ("", *discovery.uk_host.OPTIONS):
            raise ValueError("Select a UK host role from the list.")
        store.update_preferences(pid, {"uk_host_role": role})
        return app_state()
    if action == "coverage":
        store.set_coverage(pid, d["settings"])
        return app_state()
    if action == "refresh":
        return {"message": store.refresh(pid=pid)}
    if action == "add-call":
        url = d.get("url", "").strip()
        if url:
            cached = next(
                (
                    c
                    for c in store.get_calls("live", pid)
                    if c["url"].rstrip("/") == url.rstrip("/")
                    and c["checked"][:10] == store.now()[:10]
                ),
                None,
            )
            if cached:
                with store.connection() as db:
                    db.execute(
                        "INSERT OR IGNORE INTO added_calls VALUES (?,?)",
                        (pid, cached["id"]),
                    )
                return {"id": cached["id"]}
            funding.source_for_url(url)
            limit_requests(
                URL_TIMES,
                20,
                600,
                "Custom call limit reached. Try again in ten minutes.",
            )
            try:
                c = funding.fetch_url(url)
            except Exception as e:
                raise ValueError(
                    "Could not retrieve the call. Check its official URL or paste the call text."
                ) from e
            with store.connection() as db:
                db.execute(
                    "INSERT OR IGNORE INTO added_calls VALUES (?,?)", (pid, c["id"])
                )
                db.execute(
                    "INSERT OR REPLACE INTO calls VALUES (?,?,?,?,?)",
                    (c["id"], json.dumps(c), store.fingerprint(c), "New", c["source"]),
                )
        else:
            title, summary, conditions = (
                str(d.get(k, "")).strip() for k in ("title", "summary", "eligibility")
            )
            if (
                not title
                or not summary
                or len(title) > 400
                or len(summary) + len(conditions) > 20000
            ):
                raise ValueError(
                    "Provide a title and call text (20,000 characters maximum)."
                )
            c = dict(
                id="pasted-" + uuid.uuid4().hex,
                title=title,
                summary=summary,
                eligibility=conditions,
                funder="Researcher-supplied text",
                source="Pasted locally",
                url=publishers.public_url(d["reference_url"].strip())
                if d.get("reference_url")
                else "",
                status="Uncertain",
                amount=None,
                duration=None,
                deadline=None,
                checked=store.now(),
                basis="unknown",
                type="Other",
                currency="",
            )
            with store.connection() as db:
                db.execute(
                    "INSERT INTO pasted VALUES (?,?,?)", (pid, c["id"], json.dumps(c))
                )
        return {"id": c["id"]}
    if action == "synopsis":
        call = store.find_call("live", d["cid"], pid)
        if call.get("source") != portals.US or call.get("detail_level") not in (
            "listing",
            "cached synopsis",
        ):
            raise ValueError("Choose a Grants.gov listing to retrieve its synopsis.")
        limit_requests(
            URL_TIMES,
            20,
            600,
            "Detail request limit reached. Try again in ten minutes.",
        )
        full = portals.hydrate_us_listing(call)
        with store.connection() as db:
            db.execute(
                "UPDATE calls SET body=?,version=?,change='Updated' WHERE id=? AND version=?",
                (
                    json.dumps(full),
                    store.fingerprint(full),
                    call["id"],
                    call["version"],
                ),
            )
        return {"id": call["id"]}
    if action == "detail":
        c = store.find_call(origin, d.get("cid"), pid)
        c["status"] = store.deadline_status(c)
        return c | {
            "assessment": assessment.assess(
                c, store.SAMPLE if origin == "example" else p
            )
        }
    if action == "mark":
        return mark(pid, d)
    if action == "saved":
        return {"marks": store.marks(pid)}
    if action == "ideas":
        call = store.find_call(origin, d.get("cid"), pid)
        if call.get("lead"):
            raise ValueError(
                "Paste the published call objectives before drafting from a publisher lead."
            )
        live = d.get("live") is True
        feedback = d.get("feedback", "")
        if not isinstance(feedback, str) or len(feedback) > 2000:
            raise ValueError("Keep feedback under 2,000 characters.")
        if live:
            if origin == "example":
                raise ValueError("Open a live result to request AI drafting.")
            limit_requests(AI_TIMES, 10, 3600, "Hourly limit reached (10 AI requests).")
        return dict(
            ideas=assessment.ideas(
                call,
                store.SAMPLE if origin == "example" else p,
                feedback,
                live,
                d.get("previous"),
            ),
            mode="Worked example"
            if origin == "example"
            else ("AI proposal" if live else "Local draft"),
        )
    if action == "mail":
        return mailer.settings(store.DB, pid) | {"test_preview": mailer.TEST_TEXT}
    if action == "mail-save":
        return mailer.configure(store.DB, pid, d["settings"])
    if action == "mail-test":
        return mailer.test_email(store.DB, pid)
    if action == "preview":
        items = store.digest_items(pid, origin=origin)
        if origin == "example":
            return dict(
                subject="Example funding digest · Dr Daniel Bor",
                text="Example funding digest · Dr Daniel Bor\nStored example · source snapshots\n\n"
                + "\n\n".join(i["title"] + "\n" + i["text"] for i in items),
            )
        return mailer.preview(store.DB, pid, items, limit=int(p["max_digest"]))
    if action == "clear":
        if d.get("confirmation") != "CLEAR":
            raise ValueError("Type CLEAR to erase your local workspace.")
        with store.connection() as db:
            db.execute("BEGIN EXCLUSIVE")
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall():
                db.execute('DELETE FROM "' + row[0].replace('"', '""') + '"')
        assessment.clear_cache()
        store.initialize()
        return app_state()
    raise ValueError("Unknown action.")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body, mime):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(body)

    def allowed_host(self):
        return self.headers.get("Host") in {
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
        }

    def do_GET(self):
        if not self.allowed_host():
            return self.reply(403, b"Loopback access only", "text/plain")
        name = {
            "/": "index.html",
            "/example": "index.html",
            "/app.js": "app.js",
            "/style.css": "style.css",
            "/mark.svg": "mark.svg",
        }.get(urlsplit(self.path).path)
        if not name:
            return self.reply(404, b"Unknown path", "text/plain")
        body = (store.ROOT / "static" / name).read_bytes()
        if name == "index.html":
            body = body.replace(b"__TOKEN__", TOKEN.encode())
        self.reply(200, body, mimetypes.guess_type(name)[0] + "; charset=utf-8")

    def do_POST(self):
        origin = self.headers.get("Origin")
        if (
            not self.allowed_host()
            or self.headers.get("X-Workspace-Key") != TOKEN
            or (origin and origin != "http://" + self.headers["Host"])
        ):
            return self.reply(403, b"Local workspace request required", "text/plain")
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not self.path.startswith("/api/") or n < 2 or n > 250000:
                raise ValueError("Request size or path is invalid.")
            data = json.loads(self.rfile.read(n))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object.")
            result = route(self.path[5:], data)
            code = 200
        except (ValueError, RuntimeError) as e:
            result, code = {"error": str(e)[:600]}, 400
        except (TypeError, KeyError):
            result, code = (
                {"error": "A required field is missing or has an unexpected type."},
                400,
            )
        except Exception as e:
            print("Request failed:", type(e).__name__, file=sys.stderr, flush=True)
            result, code = (
                {
                    "error": "Request failed. Check the connection and local service, then retry."
                },
                500,
            )
        self.reply(code, json.dumps(result).encode(), "application/json")


def build_digest(pid, settings):
    store.refresh(cooldown=600, pid=pid)
    items = store.digest_items(pid, settings)
    settings["max_items"] = min(
        settings["max_items"], int(store.profile(pid)["max_digest"])
    )
    return items


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command", choices=["serve", "worker"], default="serve", nargs="?"
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    store.initialize()
    if args.command == "worker":
        while True:
            try:
                mailer.tick(store.DB, build_digest)
            except Exception as e:
                print(
                    "Worker cycle failed:",
                    type(e).__name__,
                    file=sys.stderr,
                    flush=True,
                )
            time.sleep(30)
    else:
        try:
            server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            address = f"http://127.0.0.1:{args.port}/"
            try:
                with urlopen(address, timeout=2) as response:
                    existing = (
                        b"<title>Research Opportunity Navigator</title>"
                        in response.read(30000)
                    )
            except OSError:
                existing = False
            if existing:
                print(f"Navigator is already running at {address}")
                if args.open:
                    webbrowser.open(address)
                return
            raise SystemExit(
                f"Port {args.port} is in use. Try ./launch serve --port {args.port + 1} --open"
            ) from None
        address = f"http://127.0.0.1:{server.server_port}"
        print(f"Research Opportunity Navigator · {address}", flush=True)
        if args.open:
            threading.Timer(0.5, lambda: webbrowser.open(address)).start()
        server.serve_forever()


if __name__ == "__main__":
    main()
