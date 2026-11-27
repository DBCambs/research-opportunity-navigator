"""Local digest schedules and a durable, idempotent Resend outbox (stdlib only)."""

from __future__ import annotations

import calendar
import json
import os
import re
import sqlite3
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc
DEFAULTS = dict(
    frequency="weekly",
    day=0,
    month_day=1,
    time="09:00",
    timezone="Europe/London",
    recipient="",
    mode="new",
    reminders=False,
    max_items=5,
)
FREQUENCIES = {"manual", "daily", "weekly", "fortnightly", "monthly"}
ADDRESS = re.compile(r"[^\s@<>,;:]+@[^\s@<>,;:]+\.[^\s@<>,;:]+")
SERVICE = "research-opportunity-navigator.service"

SCHEMA = """
CREATE TABLE IF NOT EXISTS mail_schedule(
  profile TEXT PRIMARY KEY, prefs TEXT NOT NULL, state TEXT NOT NULL,
  anchor TEXT NOT NULL, due TEXT
);
CREATE TABLE IF NOT EXISTS mail_job(
  id TEXT PRIMARY KEY, profile TEXT NOT NULL, created TEXT NOT NULL, kind TEXT NOT NULL,
  payload TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  first_attempt TEXT, retry_at TEXT, detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS mail_due ON mail_job(status,retry_at);
CREATE TABLE IF NOT EXISTS mail_seen(
  profile TEXT NOT NULL, item TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,
  job TEXT NOT NULL, PRIMARY KEY(profile,item,kind,value)
);
CREATE TABLE IF NOT EXISTS mail_event(
  id INTEGER PRIMARY KEY, profile TEXT NOT NULL, at TEXT NOT NULL,
  outcome TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_heartbeat(id INTEGER PRIMARY KEY CHECK(id=1), at TEXT);
"""


def _now():
    return datetime.now(UTC)


def _iso(dt):
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def _address(value):
    return isinstance(value, str) and len(value) <= 254 and ADDRESS.fullmatch(value)


def credentials_available():
    return bool(
        os.getenv("RESEND_API_KEY", "").strip()
        and _address(os.getenv("RESEND_FROM", ""))
    )


@contextmanager
def _db(path):
    con = sqlite3.connect(path, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        con.executescript(SCHEMA)
        with con:
            yield con
    finally:
        con.close()


def _event(con, profile, now, outcome, detail):
    con.execute(
        "INSERT INTO mail_event(profile,at,outcome,detail) VALUES(?,?,?,?)",
        (profile, _iso(now), outcome, detail),
    )


def _local_slot(day, slot, zone):
    local = datetime.combine(day, time.fromisoformat(slot))
    # Gaps advance to the first valid minute. Repeated times use the first fold.
    for _ in range(24 * 60 + 1):
        candidate = local.replace(tzinfo=zone, fold=0).astimezone(UTC)
        if candidate.astimezone(zone).replace(tzinfo=None) == local:
            return candidate
        local += timedelta(minutes=1)
    raise ValueError("Timezone has no valid local scheduling minute")


def next_run(prefs, after, anchor):
    """Next local calendar occurrence strictly after an aware timestamp."""
    frequency = prefs["frequency"]
    if frequency == "manual":
        return None
    zone = ZoneInfo(prefs["timezone"])
    today = after.astimezone(zone).date()
    first_weekday = anchor + timedelta(days=(prefs["day"] - anchor.weekday()) % 7)
    for offset in range(64):
        day = today + timedelta(days=offset)
        if frequency == "monthly" and day.day != min(
            prefs["month_day"], calendar.monthrange(day.year, day.month)[1]
        ):
            continue
        if frequency in {"weekly", "fortnightly"} and day.weekday() != prefs["day"]:
            continue
        if frequency == "fortnightly" and (day - first_weekday).days % 14:
            continue
        slot = _local_slot(day, prefs["time"], zone)
        if slot > after:
            return _iso(slot)
    raise ValueError("Unable to resolve next scheduled time")


def _validate(p):
    if p["frequency"] not in FREQUENCIES or p["mode"] not in {"new", "new_updated"}:
        raise ValueError("Choose a supported digest frequency and content mode")
    for key, low, high in (("day", 0, 6), ("month_day", 1, 31), ("max_items", 1, 50)):
        if (
            isinstance(p[key], bool)
            or not str(p[key]).isdigit()
            or not low <= int(p[key]) <= high
        ):
            raise ValueError(f"{key} must be between {low} and {high}")
        p[key] = int(p[key])
    if not isinstance(p["time"], str) or not re.fullmatch(
        r"(?:[01]\d|2[0-3]):[0-5]\d", p["time"]
    ):
        raise ValueError("Choose a time in 24-hour HH:MM format")
    try:
        ZoneInfo(p["timezone"])
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise ValueError("Use an IANA timezone such as Europe/London") from None
    if type(p["reminders"]) is not bool:
        raise ValueError("Deadline reminders must be on or off")
    if p["recipient"] and not _address(p["recipient"]):
        raise ValueError("Enter one recipient email address")


def settings(dbpath, profile_id):
    with _db(dbpath) as con:
        row = con.execute(
            "SELECT * FROM mail_schedule WHERE profile=?", (profile_id,)
        ).fetchone()
        history = con.execute(
            "SELECT at,outcome,detail FROM mail_event WHERE profile=? ORDER BY id DESC LIMIT 10",
            (profile_id,),
        ).fetchall()
        beat = con.execute("SELECT at FROM mail_heartbeat WHERE id=1").fetchone()
    p = dict(DEFAULTS)
    state, due = "disabled", None
    if row:
        p.update(json.loads(row["prefs"]))
        state, due = row["state"], row["due"]
    configured = credentials_available()
    if not configured:
        state, due = "disabled", None
    active = bool(
        beat
        and timedelta(0)
        <= _now() - datetime.fromisoformat(beat["at"])
        < timedelta(minutes=4)
    )
    return dict(
        p,
        state=state,
        configured=configured,
        next_run=due,
        status=state.capitalize() if configured else "Email delivery not configured",
        background_active=active,
        history=[dict(h) for h in history],
    )


def _cancel_pending(con, profile_id, now):
    rows = con.execute(
        "SELECT id,attempts FROM mail_job WHERE profile=? AND status='pending'",
        (profile_id,),
    ).fetchall()
    for row in rows:
        if row["attempts"] == 0:
            con.execute("DELETE FROM mail_seen WHERE job=?", (row["id"],))
        con.execute(
            "UPDATE mail_job SET status='cancelled',payload='{}' WHERE id=?",
            (row["id"],),
        )
        _event(
            con,
            profile_id,
            now,
            "Cancelled",
            "Pending digest retired after schedule settings changed.",
        )


def configure(dbpath, profile_id, payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid schedule settings")
    now = _now()
    action = payload.get("action", "")
    if action not in ("", "enable", "resume", "pause", "disable"):
        raise ValueError("Unknown schedule action")
    with _db(dbpath) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT * FROM mail_schedule WHERE profile=?", (profile_id,)
        ).fetchone()
        last = json.loads(row["prefs"]) if row else dict(DEFAULTS)
        p = {k: payload.get(k, last[k]) for k in DEFAULTS}
        _validate(p)
        state = row["state"] if row else "disabled"
        if action in {"enable", "resume"}:
            if not credentials_available():
                raise ValueError("Email delivery not configured")
            if not p["recipient"] or p["frequency"] == "manual":
                raise ValueError(
                    "Choose a recipient and a recurring frequency before enabling"
                )
            state = "enabled"
        elif action == "pause":
            state = "paused"
        elif action == "disable":
            state = "disabled"
        if (
            not credentials_available()
            or p["frequency"] == "manual"
            or not p["recipient"]
        ):
            state = "disabled"
        anchor = now.astimezone(ZoneInfo(p["timezone"])).date()
        if row and last["frequency"] == p["frequency"] and last["day"] == p["day"]:
            anchor = date.fromisoformat(row["anchor"])
        due = None
        if state == "enabled":
            cadence = ("frequency", "day", "month_day", "time", "timezone")
            if row and row["state"] == state and all(last[k] == p[k] for k in cadence):
                due = row["due"]
            else:
                due = next_run(p, now, anchor)
        if row and (
            state != row["state"] or p != last or action in {"pause", "disable"}
        ):
            _cancel_pending(con, profile_id, now)
        con.execute(
            "INSERT OR REPLACE INTO mail_schedule VALUES(?,?,?,?,?)",
            (profile_id, json.dumps(p), state, anchor.isoformat(), due),
        )
    return settings(dbpath, profile_id)


def _entries(con, profile_id, p, items, now):
    seen = {}
    for row in con.execute(
        "SELECT item,kind,value FROM mail_seen WHERE profile=?", (profile_id,)
    ):
        seen.setdefault(row["item"], set()).add((row["kind"], row["value"]))
    local_day = now.astimezone(ZoneInfo(p["timezone"])).date()
    entries = []
    used = set()
    for item in items:
        ident = str(item["id"])
        if ident in used:
            continue
        used.add(ident)
        version = str(item["version"])
        history = seen.get(ident, set())
        keys = []
        reasons = []
        raw_deadline = item.get("deadline") or ""
        deadline = None
        try:
            deadline = date.fromisoformat(raw_deadline[:10])
            if "T" in raw_deadline:
                instant = datetime.fromisoformat(raw_deadline)
                if instant.tzinfo:
                    if instant <= now:
                        continue
                    deadline = instant.astimezone(ZoneInfo(p["timezone"])).date()
        except (TypeError, ValueError):
            pass
        if deadline and deadline < local_day:
            continue
        recent = True
        if p["frequency"] == "weekly":
            first_seen = item.get("first_seen")
            recent = bool(
                first_seen
                and datetime.fromisoformat(first_seen) >= now - timedelta(days=7)
            )
        if not history and recent:
            reasons.append("New")
            keys.append(("version", version))
        elif (
            history
            and p["mode"] == "new_updated"
            and ("version", version) not in history
        ):
            reasons.append("Updated")
            keys.append(("version", version))
        if (
            p["reminders"]
            and deadline
            and (deadline - local_day).days <= 7
            and ("reminder", raw_deadline) not in history
        ):
            reasons.append("Deadline within 7 days")
            keys.append(("reminder", raw_deadline))
        if keys:
            entries.append(
                dict(
                    id=ident,
                    title=str(item["title"])[:500],
                    text=str(item["text"])[:5000],
                    reason=" · ".join(reasons),
                    keys=keys,
                )
            )
        if len(entries) == p["max_items"]:
            break
    return entries


def _render(entries):
    count = len(entries)
    subject = f"Research Opportunity Navigator · {count} opportunit" + (
        "y" if count == 1 else "ies"
    )
    blocks = [f"{e['reason']} | {e['title']}\n{e['text']}" for e in entries]
    return dict(
        subject=subject,
        text="\n\n".join([subject, *blocks])
        if entries
        else "No new or updated opportunities or deadline reminders match these digest settings.",
        items=entries,
    )


def preview(dbpath, profile_id, items, limit=None):
    p = settings(dbpath, profile_id)
    if limit is not None:
        p["max_items"] = min(p["max_items"], max(1, int(limit)))
    with _db(dbpath) as con:
        return _render(_entries(con, profile_id, p, items, _now()))


class DeliveryError(Exception):
    def __init__(self, message, *, permanent=False):
        super().__init__(message)
        self.permanent = permanent


def _resend(payload, key):
    request = Request(
        "https://api.resend.com/emails",
        json.dumps(payload).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "ResearchOpportunityNavigator/1",
            "Authorization": "Bearer " + os.environ["RESEND_API_KEY"],
            "Idempotency-Key": key,
        },
    )
    try:
        with urlopen(request, timeout=15) as response:
            message_id = json.loads(response.read(8192)).get("id")
        if not isinstance(message_id, str) or not re.fullmatch(
            r"[a-zA-Z0-9-]{1,128}", message_id
        ):
            raise DeliveryError("Unrecognised provider acknowledgement")
        return message_id
    except HTTPError as exc:
        advice = {
            401: "Check the sending API key.",
            403: "Check sending permission and the verified sender domain.",
            422: "Check the recipient and verified sender.",
            429: "Provider rate limit reached.",
        }
        raise DeliveryError(
            f"Resend HTTP {exc.code}. {advice.get(exc.code, 'Check the provider dashboard.')}",
            permanent=400 <= exc.code < 500 and exc.code not in (408, 409, 425, 429),
        ) from None
    except (URLError, OSError, ValueError, AttributeError):
        raise DeliveryError(
            "No usable provider acknowledgement. Check connectivity and the provider dashboard."
        ) from None


def _enqueue(con, profile_id, kind, payload, now, entries=()):
    key = str(uuid.uuid4())
    con.execute(
        "INSERT INTO mail_job(id,profile,created,kind,payload,status,retry_at) VALUES(?,?,?,?,?,'pending',?)",
        (key, profile_id, _iso(now), kind, json.dumps(payload), _iso(now)),
    )
    for entry in entries:
        for tag, value in entry["keys"]:
            con.execute(
                "INSERT INTO mail_seen VALUES(?,?,?,?,?)",
                (profile_id, entry["id"], tag, value, key),
            )
    return key


def _deliver(dbpath, key, now, send):
    # Commit the claim and immutable payload before crossing the network boundary.
    with _db(dbpath) as con:
        con.execute("BEGIN IMMEDIATE")
        job = con.execute(
            "SELECT * FROM mail_job WHERE id=? AND status='pending' AND retry_at<=?",
            (key, _iso(now)),
        ).fetchone()
        if not job or not credentials_available():
            return
        if job["first_attempt"] and now - datetime.fromisoformat(
            job["first_attempt"]
        ) >= timedelta(hours=23):
            con.execute(
                "UPDATE mail_job SET status='uncertain',payload='{}' WHERE id=?", (key,)
            )
            _event(
                con,
                job["profile"],
                now,
                "Unconfirmed",
                "Retry window expired. Check Resend logs. Duplicate resend suppressed.",
            )
            return
        con.execute(
            """UPDATE mail_job SET attempts=attempts+1,first_attempt=COALESCE(first_attempt,?),retry_at=?
                       WHERE id=?""",
            (_iso(now), _iso(now + timedelta(minutes=2)), key),
        )
    try:
        receipt = send(json.loads(job["payload"]), "ron/" + key)
        outcome, detail, status = (
            "Provider accepted",
            f"{job['kind'].capitalize()} accepted by Resend. ID {receipt}",
            "accepted",
        )
    except DeliveryError as exc:
        detail = str(exc)
        if exc.permanent and job["attempts"]:
            outcome, status = "Unconfirmed", "uncertain"
            detail += " An earlier request may have succeeded. Check Resend logs."
        elif exc.permanent:
            outcome, status = "Provider rejected", "rejected"
        else:
            outcome, status = "Awaiting retry", "pending"
    with _db(dbpath) as con:
        con.execute("BEGIN IMMEDIATE")
        _event(con, job["profile"], now, outcome, detail)
        if status == "rejected":
            con.execute("DELETE FROM mail_seen WHERE job=?", (key,))
        delay = min(60, 2 ** min(job["attempts"] + 1, 6))
        con.execute(
            """UPDATE mail_job SET status=?,detail=?,retry_at=?,
                    payload=CASE WHEN ?='pending' THEN payload ELSE '{}' END WHERE id=? AND status='pending'""",
            (status, detail, _iso(now + timedelta(minutes=delay)), status, key),
        )


TEST_TEXT = "This is your requested Research Opportunity Navigator test email. Scheduled delivery is controlled separately in your local app."


def test_email(dbpath, profile_id):
    now = _now()
    p = settings(dbpath, profile_id)
    if not p["configured"]:
        raise ValueError("Email delivery not configured")
    if not p["recipient"]:
        raise ValueError("Save a recipient before sending a test email")
    with _db(dbpath) as con:
        con.execute("BEGIN IMMEDIATE")
        recent = con.execute(
            """SELECT 1 FROM mail_job WHERE profile=? AND kind='test'
                              AND (status='pending' OR created>?)""",
            (profile_id, _iso(now - timedelta(minutes=1))),
        ).fetchone()
        if recent:
            raise ValueError(
                "A recent test is recorded. Check delivery history before retrying."
            )
        key = _enqueue(
            con,
            profile_id,
            "test",
            dict(
                to=[p["recipient"]],
                **{"from": os.environ["RESEND_FROM"]},
                subject="Research Opportunity Navigator · test email",
                text=TEST_TEXT,
            ),
            now,
        )
    _deliver(dbpath, key, now, _resend)
    return settings(dbpath, profile_id)


def tick(dbpath, build_digest, *, now=None, send=None):
    """Run one worker cycle. build_digest may refresh sources before returning matches."""
    now = now or _now()
    with _db(dbpath) as con:
        con.execute("INSERT OR REPLACE INTO mail_heartbeat VALUES(1,?)", (_iso(now),))
        if not credentials_available():
            for row in con.execute(
                "SELECT profile FROM mail_schedule WHERE state='enabled'"
            ).fetchall():
                _cancel_pending(con, row["profile"], now)
                _event(
                    con,
                    row["profile"],
                    now,
                    "Disabled",
                    "Email delivery not configured",
                )
            con.execute(
                "UPDATE mail_schedule SET state='disabled',due=NULL WHERE state='enabled'"
            )
            return
        due = con.execute(
            "SELECT * FROM mail_schedule WHERE state='enabled' AND due<=?", (_iso(now),)
        ).fetchall()
    for row in due:
        p = json.loads(row["prefs"])
        pid = row["profile"]
        try:
            items = list(build_digest(pid, p))
        except Exception:
            with _db(dbpath) as con:
                if con.execute(
                    "UPDATE mail_schedule SET due=? WHERE profile=? AND due=? AND state='enabled'",
                    (_iso(now + timedelta(minutes=10)), pid, row["due"]),
                ).rowcount:
                    _event(
                        con,
                        pid,
                        now,
                        "Source error",
                        "Could not prepare digest. Check source status. Retry in ten minutes.",
                    )
            continue
        with _db(dbpath) as con:
            con.execute("BEGIN IMMEDIATE")
            following = next_run(p, now, date.fromisoformat(row["anchor"]))
            if not con.execute(
                "UPDATE mail_schedule SET due=? WHERE profile=? AND due=? AND state='enabled' AND prefs=?",
                (following, pid, row["due"], row["prefs"]),
            ).rowcount:
                continue
            pending = con.execute(
                "SELECT * FROM mail_job WHERE profile=? AND kind='digest' AND status='pending'",
                (pid,),
            ).fetchall()
            retry_existing = False
            for old in pending:
                if old["first_attempt"] and now - datetime.fromisoformat(
                    old["first_attempt"]
                ) < timedelta(hours=23):
                    retry_existing = True
                    continue
                # An unattempted stale snapshot can be rebuilt from current matches.
                # An old ambiguous receipt stays reserved to avoid duplicate mail.
                attempted = bool(old["first_attempt"])
                if not attempted:
                    con.execute("DELETE FROM mail_seen WHERE job=?", (old["id"],))
                con.execute(
                    "UPDATE mail_job SET status=?,payload='{}' WHERE id=?",
                    ("uncertain" if attempted else "cancelled", old["id"]),
                )
                _event(
                    con,
                    pid,
                    now,
                    "Unconfirmed" if attempted else "Superseded",
                    "Previous digest acknowledgement unknown. Check Resend logs."
                    if attempted
                    else "Rebuilt missed digest from current matches.",
                )
            if retry_existing:
                continue
            entries = _entries(con, pid, p, items, now)
            if not entries:
                _event(
                    con,
                    pid,
                    now,
                    "Skipped",
                    "No matching new calls, updates or reminders.",
                )
                continue
            content = _render(entries)
            _enqueue(
                con,
                pid,
                "digest",
                {
                    "from": os.environ["RESEND_FROM"],
                    "to": [p["recipient"]],
                    "subject": content["subject"],
                    "text": content["text"],
                },
                now,
                entries,
            )
    with _db(dbpath) as con:
        jobs = con.execute(
            "SELECT id FROM mail_job WHERE status='pending' AND retry_at<=?",
            (_iso(now),),
        ).fetchall()
    for job in jobs:
        _deliver(dbpath, job["id"], now, send or _resend)


def service_unit():
    """A per-user systemd worker for this interpreter and checkout."""
    app = Path(__file__).resolve().with_name("app.py")
    if not app.exists():
        raise SystemExit("Keep mailer.py beside app.py in the installed project")

    def quote(value):
        value = str(value)
        if any(ch in value for ch in "\n\r\0"):
            raise ValueError("Unsupported path for systemd unit")
        return (
            '"'
            + value.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("%", "%%")
            .replace("$", "$$")
            + '"'
        )

    return (
        "[Unit]\nDescription=Research Opportunity Navigator digest worker\n\n[Service]\nType=simple\n"
        f"ExecStart={quote(sys.executable)} {quote(app)} worker\n"
        "Restart=on-failure\nRestartSec=15\nUMask=0077\n\n[Install]\nWantedBy=default.target\n"
    )


def install_service():
    unitdir = (
        Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"
    )
    unitdir.mkdir(parents=True, exist_ok=True)
    (unitdir / SERVICE).write_text(service_unit(), encoding="utf-8")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", SERVICE], check=True)


if __name__ == "__main__":
    if sys.argv[1:] != ["install-service"]:
        raise SystemExit("Usage: python3 mailer.py install-service")
    install_service()
