"""Profile-specific workspace, source cache and reproducible digest selection."""

import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import assessment
import discovery
import portals
import funding

ROOT = Path(__file__).resolve().parent
DATA = Path(
    os.environ.get(
        "RON_DATA_DIR", Path.home() / ".local/share/research-opportunity-navigator"
    )
)
DB = DATA / "workspace.sqlite3"
PROFILE_FIELDS = """name institution country role stage interests methods expertise directions scholar_url orcid_url
institution_url publications datasets equipment collaborators resources excluded applicant_role collaboration orientation
priority_topics currency min_amount max_amount grant_type preferred_funders excluded_funders geography institutional_restriction
deadline_from deadline_to prep_days duration_min duration_max max_digest""".split()
DEFAULT = dict.fromkeys(PROFILE_FIELDS, "")
DEFAULT.update(
    name="My research profile",
    currency="GBP",
    applicant_role="Principal investigator",
    collaboration="Consider new collaborations",
    orientation="Balanced",
    max_digest="5",
    **discovery.validate({}),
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
        CREATE TABLE IF NOT EXISTS discovery_dates(cid TEXT PRIMARY KEY, first_seen TEXT);
        INSERT OR IGNORE INTO discovery_dates SELECT id,NULL FROM calls;
        CREATE TRIGGER IF NOT EXISTS date_new_call AFTER INSERT ON calls
        WHEN NOT EXISTS (SELECT 1 FROM discovery_dates WHERE cid=NEW.id)
        BEGIN
            INSERT INTO discovery_dates VALUES(NEW.id,strftime('%Y-%m-%dT%H:%M:%S+00:00','now'));
        END;
        CREATE TABLE IF NOT EXISTS pasted(pid TEXT, id TEXT, body TEXT, PRIMARY KEY(pid,id));
        CREATE TABLE IF NOT EXISTS retrieval(source TEXT PRIMARY KEY, checked TEXT, ok TEXT, error TEXT, count INTEGER);
        CREATE TABLE IF NOT EXISTS search_runs(source TEXT, depth TEXT, query TEXT, checked TEXT, ok TEXT,
            error TEXT, count INTEGER, lease TEXT, PRIMARY KEY(source,depth,query));
        CREATE TABLE IF NOT EXISTS search_members(source TEXT, depth TEXT, query TEXT, cid TEXT,
            PRIMARY KEY(source,depth,query,cid));
        CREATE TABLE IF NOT EXISTS added_calls(pid TEXT,cid TEXT, PRIMARY KEY(pid,cid));
        CREATE TABLE IF NOT EXISTS marks(pid TEXT, origin TEXT, cid TEXT, kind TEXT, state TEXT, body TEXT,
            PRIMARY KEY(pid, origin, cid, kind));
        CREATE TABLE IF NOT EXISTS workspace(key TEXT PRIMARY KEY, value TEXT);
        """)
        if not db.execute(
            "SELECT 1 FROM workspace WHERE key='coverage-migration'"
        ).fetchone():
            db.execute(
                "INSERT OR IGNORE INTO search_runs SELECT source,'quick','',checked,ok,error,count,NULL FROM retrieval"
            )
            db.execute(
                "INSERT OR IGNORE INTO search_members SELECT source,'quick','',id FROM calls"
            )
            db.execute("INSERT INTO workspace VALUES ('coverage-migration','1')")
        if not db.execute("SELECT 1 FROM profiles LIMIT 1").fetchone():
            db.execute(
                "INSERT INTO profiles VALUES (?,?)", ("first", json.dumps(DEFAULT))
            )
            db.execute("INSERT OR REPLACE INTO workspace VALUES ('active','first')")


def valid_profile(data):
    if not isinstance(data, dict):
        raise ValueError("Choose a Navigator profile JSON object.")
    result = DEFAULT | discovery.validate(data)
    for key in PROFILE_FIELDS:
        if key in data:
            if (
                not isinstance(data[key], (str, int))
                or isinstance(data[key], bool)
                or len(str(data[key])) > 16000
            ):
                raise ValueError(f"Invalid field: {key}")
            result[key] = str(data[key]).strip()
    if (
        len(tokens(result["priority_topics"])) > 30
        or len(result["priority_topics"]) > 1000
    ):
        raise ValueError(
            "Use up to 30 comma-separated priority topics (1,000 characters total)."
        )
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


def set_coverage(pid, settings):
    update_preferences(pid, discovery.validate(settings))


def update_preferences(pid, selected):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT body FROM profiles WHERE id=?", (pid,)).fetchone()
        if row is None:
            raise ValueError("Profile no longer exists.")
        db.execute(
            "UPDATE profiles SET body=? WHERE id=?",
            (json.dumps(json.loads(row[0]) | selected), pid),
        )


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


def coverage(p):
    with connection() as db:
        return [
            dict(row)
            for scope in discovery.scopes(p)
            if (
                row := db.execute(
                    "SELECT source,checked,ok,error,count FROM search_runs WHERE source=? AND depth=? AND query=? AND checked IS NOT NULL",
                    scope,
                ).fetchone()
            )
        ]


def refresh(cooldown=120, pid=None):
    p = profile(pid) if pid else DEFAULT
    pending = []
    # Claim individual source/depth/query combinations across the browser and worker processes.
    # A recently checked narrow search cannot block a newly selected funder or deeper request.
    started = now()
    stale = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(
        timespec="seconds"
    )
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=cooldown)).isoformat(
        timespec="seconds"
    )
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        for scope in discovery.scopes(p):
            row = db.execute(
                "SELECT checked,lease FROM search_runs WHERE source=? AND depth=? AND query=?",
                scope,
            ).fetchone()
            if row and (
                row["lease"]
                and row["lease"] > stale
                or cooldown
                and row["checked"]
                and row["checked"] > cutoff
            ):
                continue
            db.execute(
                """INSERT INTO search_runs(source,depth,query,lease) VALUES (?,?,?,?)
                          ON CONFLICT(source,depth,query) DO UPDATE SET lease=excluded.lease""",
                (*scope, started),
            )
            pending.append(scope)
    if not pending:
        return "Showing cached results. The selected searches were recently refreshed or are running."
    for scope, calls, error in discovery.retrieve(pending):
        checked = now()
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM search_runs WHERE source=? AND depth=? AND query=? AND lease=?",
                (*scope, started),
            ).fetchone():
                continue
            if not error:
                db.execute(
                    "DELETE FROM search_members WHERE source=? AND depth=? AND query=?",
                    scope,
                )
            for c in calls:
                old = db.execute(
                    "SELECT body,version FROM calls WHERE id=?", (c["id"],)
                ).fetchone()
                if c.get("detail_level") == "listing" and old:
                    c = portals.merge_listing(c, json.loads(old["body"]))
                version = fingerprint(c)
                change = (
                    "New"
                    if not old
                    else ("Updated" if old["version"] != version else "Unchanged")
                )
                db.execute(
                    "INSERT OR REPLACE INTO calls VALUES (?,?,?,?,?)",
                    (c["id"], json.dumps(c), version, change, scope[0]),
                )
                db.execute(
                    "INSERT OR IGNORE INTO search_members VALUES (?,?,?,?)",
                    (*scope, c["id"]),
                )
            db.execute(
                """UPDATE search_runs SET checked=?,ok=CASE WHEN ?='' THEN ? ELSE ok END,error=?,count=?,lease=NULL
                          WHERE source=? AND depth=? AND query=?""",
                (checked, error, checked, error, len(calls), *scope),
            )
    return f"Refreshed {len(pending)} sources. See source coverage for counts and retrieval issues."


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


def get_calls(origin, pid=None, scoped_profile=None):
    if origin == "example":
        return [
            dict(c, change="Snapshot", version=fingerprint(c))
            for c in funding.load_examples()
        ]
    if origin != "live":
        raise ValueError("Unknown collection.")
    with connection() as db:
        sql = "SELECT calls.*,first_seen FROM calls LEFT JOIN discovery_dates ON calls.id=discovery_dates.cid"
        args = []
        if scoped_profile is not None:
            scopes = discovery.scopes(scoped_profile)
            slots = ",".join("(?,?,?)" for scope in scopes)
            names = ",".join("?" for scope in scopes)
            sql += f""" WHERE id IN (SELECT cid FROM search_members WHERE (source,depth,query) IN ({slots}))
                OR (source IN ({names}) AND id IN (SELECT cid FROM added_calls WHERE pid=?))"""
            args = (
                [value for scope in scopes for value in scope]
                + [scope[0] for scope in scopes]
                + [pid]
            )
        calls = [
            json.loads(r["body"])
            | dict(change=r["change"], version=r["version"], first_seen=r["first_seen"])
            for r in db.execute(sql, args)
        ]
        for row in db.execute("SELECT body FROM pasted WHERE pid=?", (pid,)):
            call = json.loads(row[0])
            calls.append(call | dict(change="Pasted", version=fingerprint(call)))
        return calls


def find_call(origin, cid, pid=None):
    if origin == "live":
        with connection() as db:
            row = db.execute("SELECT * FROM calls WHERE id=?", (cid,)).fetchone()
            if row:
                return json.loads(row["body"]) | dict(
                    change=row["change"], version=row["version"]
                )
            row = db.execute(
                "SELECT body FROM pasted WHERE pid=? AND id=?", (pid, cid)
            ).fetchone()
            if row:
                c = json.loads(row[0])
                return c | dict(change="Pasted", version=fingerprint(c))
    elif origin == "example":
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


def ranking(c, p):
    text = c["title"] + " " + c.get("summary", "")
    priorities = [
        term
        for term in dict.fromkeys(tokens(p["priority_topics"]))
        if assessment._phrase(term, text)
    ]
    preferred = any(s in c["funder"].casefold() for s in tokens(p["preferred_funders"]))
    fit = c["assessment"]
    profile_terms = assessment._terms(
        " ".join(p[k] for k in assessment.RESEARCH_FIELDS)
    )
    score = (
        fit["eligibility"] != "Ineligible" and c["status"] != "Closed",
        len(priorities),
        {"Direct topic overlap": 2, "Related research area": 1}.get(fit["fit"], 0),
        preferred,
        len(profile_terms & assessment._terms(text)),
    )
    reasons = []
    if priorities:
        reasons.append("Priority topics: " + ", ".join(priorities))
    if preferred:
        reasons.append("Preferred funder")
    reasons.append(fit["fit_reason"])
    return dict(order=score, priority_matches=priorities, reason=" · ".join(reasons))


def results(pid, origin, include_closed=False):
    p = SAMPLE if origin == "example" else profile(pid)
    ignored = {
        m["cid"]
        for m in marks(pid)
        if m["origin"] == origin and m["kind"] == "call" and m["state"] == "dismissed"
    }
    out = []
    for c in get_calls(origin, pid, p):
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
        if (
            origin == "live"
            and p["uk_host_role"]
            and a["uk_host"]["role"] != p["uk_host_role"]
        ):
            continue
        if origin == "live" and a["fit"] == "Excluded topic":
            continue
        out.append(c | {"assessment": a})
    unique = {}
    # Prefer a direct call record over a feed lead linking to the same publisher page.
    for c in sorted(out, key=lambda c: bool(c.get("lead"))):
        key = c["url"].split("#", 1)[0].rstrip("/") if c["url"] else c["id"]
        unique.setdefault(key, c)
    for c in unique.values():
        c["ranking"] = ranking(c, p)
    return sorted(unique.values(), key=lambda c: c["ranking"]["order"], reverse=True)


def digest_items(pid, settings=None, origin="live"):
    p = SAMPLE if origin == "example" else profile(pid)
    shortlist = {
        m["cid"] for m in marks(pid) if m["origin"] == origin and m["state"] == "saved"
    }
    entries = []
    for c in results(pid, origin):
        a = c["assessment"]
        if origin == "live":
            if (
                c.get("lead")
                or a["eligibility"] == "Ineligible"
                or c["source"] == "Pasted locally"
            ):
                continue
            if (
                c["id"] not in shortlist
                and not c["ranking"]["priority_matches"]
                and a["fit"]
                not in (
                    "Direct topic overlap",
                    "Related research area",
                )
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
                first_seen=c.get("first_seen"),
                version=c["version"],
                title=c["title"],
                deadline=c.get("deadline"),
                text="\n".join(lines),
            )
        )
    return entries
