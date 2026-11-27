"""Profile-specific workspace, source cache and reproducible digest selection."""

import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import assessment
import funding

ROOT = Path(__file__).resolve().parent
DATA = Path(
    os.environ.get(
        "RON_DATA_DIR", Path.home() / ".local/share/research-opportunity-navigator"
    )
)
DB = DATA / "workspace.sqlite3"
LOCK = threading.Lock()
PROFILE_FIELDS = """name institution country role stage interests methods expertise directions scholar_url orcid_url
institution_url publications datasets equipment collaborators resources excluded applicant_role collaboration orientation
currency min_amount max_amount grant_type preferred_funders excluded_funders geography institutional_restriction
deadline_from deadline_to prep_days duration_min duration_max max_digest""".split()
DEFAULT = dict.fromkeys(PROFILE_FIELDS, "")
DEFAULT.update(
    name="My research profile",
    currency="GBP",
    applicant_role="Principal investigator",
    collaboration="Consider new collaborations",
    orientation="Balanced",
    max_digest="5",
)
SAMPLE = DEFAULT | json.loads((ROOT / "example_profile.json").read_text())


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connection():
    db = sqlite3.connect(DB, timeout=20)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    with connection() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS profiles(id TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY, body TEXT, version TEXT, change TEXT, source TEXT);
        CREATE TABLE IF NOT EXISTS pasted(pid TEXT, id TEXT, body TEXT, PRIMARY KEY(pid,id));
        CREATE TABLE IF NOT EXISTS retrieval(source TEXT PRIMARY KEY, checked TEXT, ok TEXT, error TEXT, count INTEGER);
        CREATE TABLE IF NOT EXISTS marks(pid TEXT, origin TEXT, cid TEXT, kind TEXT, state TEXT, body TEXT,
            PRIMARY KEY(pid, origin, cid, kind));
        CREATE TABLE IF NOT EXISTS workspace(key TEXT PRIMARY KEY, value TEXT);
        """)
        if not db.execute("SELECT 1 FROM profiles LIMIT 1").fetchone():
            db.execute(
                "INSERT INTO profiles VALUES (?,?)", ("first", json.dumps(DEFAULT))
            )
            db.execute("INSERT OR REPLACE INTO workspace VALUES ('active','first')")


def valid_profile(data):
    if not isinstance(data, dict):
        raise ValueError("Choose a Navigator profile JSON object.")
    result = DEFAULT.copy()
    for key in PROFILE_FIELDS:
        if key in data:
            if (
                not isinstance(data[key], (str, int))
                or isinstance(data[key], bool)
                or len(str(data[key])) > 16000
            ):
                raise ValueError(f"Invalid field: {key}")
            result[key] = str(data[key]).strip()
    if not result["name"]:
        raise ValueError("Enter a profile name.")
    for key in ("institution_url", "orcid_url", "scholar_url"):
        if result[key] and (
            urlsplit(result[key]).scheme not in {"https", "http"}
            or not urlsplit(result[key]).hostname
        ):
            raise ValueError("Profile links must be HTTP or HTTPS links.")
    for key in (
        "min_amount",
        "max_amount",
        "prep_days",
        "duration_min",
        "duration_max",
        "max_digest",
    ):
        if result[key] and (
            not result[key].isascii()
            or not result[key].isdigit()
            or len(result[key]) > 13
        ):
            raise ValueError(f"Enter a nonnegative whole number for {key}.")
    if not 1 <= int(result["max_digest"] or 0) <= 50:
        raise ValueError("Digest length must be 1 to 50.")
    for key in ("deadline_from", "deadline_to"):
        if result[key]:
            date.fromisoformat(result[key])
    for lo, hi in [
        ("min_amount", "max_amount"),
        ("duration_min", "duration_max"),
        ("deadline_from", "deadline_to"),
    ]:
        if result[lo] and result[hi]:
            a, b = result[lo], result[hi]
            if a > b if lo.startswith("deadline") else int(a) > int(b):
                raise ValueError("Minimum must be at or below maximum.")
    return result


def profile(pid):
    with connection() as db:
        row = db.execute("SELECT body FROM profiles WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise ValueError("Profile no longer exists. Reload the workspace.")
    return DEFAULT | json.loads(row[0])


def save_profile(pid, data):
    p = valid_profile(data)
    if pid:
        profile(pid)
    pid = pid or uuid.uuid4().hex
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO profiles VALUES (?,?)", (pid, json.dumps(p)))
        db.execute("INSERT OR REPLACE INTO workspace VALUES ('active',?)", (pid,))
    return pid


def fingerprint(call):
    fields = (
        "title",
        "funder",
        "summary",
        "eligibility",
        "amount",
        "currency",
        "basis",
        "duration",
        "deadline",
        "status",
        "type",
        "amount_note",
        "amount_min",
        "duration_note",
        "deadline_note",
    )
    content = json.dumps([call.get(k) for k in fields], ensure_ascii=False)
    return hashlib.sha256(content.encode()).hexdigest()[:24]


def refresh(cooldown=120):
    if not LOCK.acquire(blocking=False):
        raise ValueError("A refresh is already running.")
    try:
        with connection() as db:
            # A DB lease also coordinates the background worker with the web process.
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT value FROM workspace WHERE key='refresh'"
            ).fetchone()
            if row and datetime.now(timezone.utc) - datetime.fromisoformat(
                row[0]
            ) < timedelta(seconds=cooldown):
                return "Showing the local cache from the recent refresh."
            db.execute(
                "INSERT OR REPLACE INTO workspace VALUES ('refresh',?)", (now(),)
            )
        for source, calls, error in funding.fetch_sources():
            checked = now()
            with connection() as db:
                for c in calls:
                    version = fingerprint(c)
                    old = db.execute(
                        "SELECT version FROM calls WHERE id=?", (c["id"],)
                    ).fetchone()
                    change = (
                        "New"
                        if not old
                        else ("Updated" if old[0] != version else "Unchanged")
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO calls VALUES (?,?,?,?,?)",
                        (c["id"], json.dumps(c), version, change, source),
                    )
                old = db.execute(
                    "SELECT ok FROM retrieval WHERE source=?", (source,)
                ).fetchone()
                db.execute(
                    "INSERT OR REPLACE INTO retrieval VALUES (?,?,?,?,?)",
                    (
                        source,
                        checked,
                        (old[0] if old else None) if error else checked,
                        error or "",
                        len(calls),
                    ),
                )
        return "Refresh complete. See source coverage for counts and retrieval errors."
    finally:
        LOCK.release()


def deadline_status(c, instant=None):
    instant = instant or datetime.now(timezone.utc)
    status = c.get("status") or "Uncertain"
    value = c.get("deadline")
    if value:
        try:
            if len(value) == 10:
                if date.fromisoformat(value) < instant.date():
                    return "Closed"
            else:
                end = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if end.tzinfo and end <= instant:
                    return "Closed"
        except ValueError:
            return "Uncertain"
    return status


def tokens(text):
    return [
        v.strip().casefold() for v in text.replace(";", ",").split(",") if v.strip()
    ]


def matches(c, p):
    funder = c["funder"].casefold()
    if any(s in funder for s in tokens(p["excluded_funders"])):
        return False
    if (
        p["grant_type"]
        and p["grant_type"].casefold() not in c.get("type", "").casefold()
    ):
        return False
    if p["min_amount"] or p["max_amount"]:
        if (
            c.get("currency") != p["currency"]
            or c.get("basis") != "total"
            or c.get("amount") is None
        ):
            return False
        if c["amount"] < int(p["min_amount"] or 0) or (
            c.get("amount_min") or c["amount"]
        ) > int(p["max_amount"] or 10**16):
            return False
    if p["duration_min"] or p["duration_max"]:
        if c.get("duration") is None or not int(p["duration_min"] or 0) <= c[
            "duration"
        ] <= int(p["duration_max"] or 99999):
            return False
    if p["deadline_from"] or p["deadline_to"] or int(p["prep_days"] or 0):
        day = (c.get("deadline") or "")[:10]
        earliest = max(
            p["deadline_from"],
            (
                date.today() + timedelta(days=min(365000, int(p["prep_days"] or 0)))
            ).isoformat(),
        )
        if not day or day < earliest or day > (p["deadline_to"] or "9999"):
            return False
    evidence = (c.get("eligibility", "") + " " + c.get("summary", "")).casefold()
    for k in ("geography", "institutional_restriction"):
        if p[k] and not any(s in evidence for s in tokens(p[k])):
            return False
    return True


def get_calls(origin, pid=None):
    if origin == "example":
        return [
            dict(c, change="Snapshot", version=fingerprint(c))
            for c in funding.load_examples()
        ]
    if origin != "live":
        raise ValueError("Unknown collection.")
    with connection() as db:
        calls = [
            json.loads(r["body"]) | dict(change=r["change"], version=r["version"])
            for r in db.execute("SELECT * FROM calls")
        ]
        for row in db.execute("SELECT body FROM pasted WHERE pid=?", (pid,)):
            call = json.loads(row[0])
            calls.append(call | dict(change="Pasted", version=fingerprint(call)))
        return calls


def find_call(origin, cid, pid=None):
    for c in get_calls(origin, pid):
        if c["id"] == cid:
            return c
    raise ValueError("Opportunity is unavailable.")


def marks(pid):
    with connection() as db:
        return [
            dict(r) | {"body": json.loads(r["body"])}
            for r in db.execute("SELECT * FROM marks WHERE pid=?", (pid,))
        ]


def rank(c, p):
    text = (c["title"] + " " + c.get("summary", "")).casefold()
    words = set(
        re.findall(
            r"[a-z]{4,}",
            " ".join(
                p[k] for k in ("interests", "methods", "expertise", "directions")
            ).casefold(),
        )
    )
    return (
        any(s in c["funder"].casefold() for s in tokens(p["preferred_funders"])),
        {"Direct topic overlap": 2, "Related research area": 1}.get(
            c["assessment"]["fit"], 0
        ),
        sum(w in text for w in words),
    )


def results(pid, origin, include_closed=False):
    p = SAMPLE if origin == "example" else profile(pid)
    ignored = {
        m["cid"]
        for m in marks(pid)
        if m["origin"] == origin and m["kind"] == "call" and m["state"] == "dismissed"
    }
    out = []
    for c in get_calls(origin, pid):
        c["status"] = deadline_status(c)
        if c["id"] in ignored or (
            origin == "live"
            and (
                not matches(c, p)
                or (c["status"].lower() == "closed" and not include_closed)
            )
        ):
            continue
        a = assessment.assess(c, p)
        if origin == "live" and a["fit"] == "Excluded topic":
            continue
        out.append(c | {"assessment": a})
    return sorted(out, key=lambda c: rank(c, p), reverse=True)


def digest_items(pid, settings=None, origin="live"):
    p = SAMPLE if origin == "example" else profile(pid)
    shortlist = {
        m["cid"] for m in marks(pid) if m["origin"] == origin and m["state"] == "saved"
    }
    entries = []
    for c in results(pid, origin):
        a = c["assessment"]
        if origin == "live":
            if a["eligibility"] == "Ineligible" or c["source"] == "Pasted locally":
                continue
            if c["id"] not in shortlist and a["fit"] not in (
                "Direct topic overlap",
                "Related research area",
            ):
                continue
            # Old snapshots remain useful in the explorer, but do not belong in scheduled mail.
            if date.fromisoformat(c["checked"][:10]) < date.today() - timedelta(days=7):
                continue
        deadline = c.get("deadline") or c.get("deadline_note") or "Deadline unconfirmed"
        lines = [
            c["funder"],
            f"{c['status']} · {deadline}",
            f"Checked {c['checked'][:10]}",
            c.get("example_fit") or a["fit_reason"],
            a["eligibility"],
        ]
        if a["missing"]:
            lines.append("Check: " + a["missing"][0])
        try:
            proposals = assessment.ideas(c, p)
            selected = proposals[2 if p["orientation"] == "Exploratory" else 0]
            lines.extend(
                [
                    "Provisional idea: " + selected["title"],
                    "Next step: " + selected["next_step"],
                ]
            )
        except assessment.IdeaError:
            pass
        lines.append(c["url"])
        entries.append(
            dict(
                id=c["id"],
                version=c["version"],
                title=c["title"],
                deadline=c.get("deadline"),
                text="\n".join(lines),
            )
        )
    return entries
