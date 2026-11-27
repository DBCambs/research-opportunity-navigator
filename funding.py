"""Bounded public-page adapters for UKRI Funding Finder and Wellcome."""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup


UKRI = "https://www.ukri.org/opportunity/"
UKRI_INDEX = UKRI + "?filter_status%5B%5D=open"
UKRI_WATCH = ("mrc-research-grant-applicant-led", "esrc-applicant-led-explore-awards")
WELLCOME = "https://wellcome.org/research-funding/schemes/"
WELLCOME_WATCH = (
    "wellcome-discovery-awards",
    "wellcome-career-development-awards",
    "wellcome-early-career-awards",
)
MAX_NEW_UKRI = 6
UK_TIME = ZoneInfo("Europe/London")
HEADERS = {"User-Agent": "ResearchOpportunityNavigator/1.0 (local funding reader)"}


def load_examples():
    return json.loads(
        Path(__file__).with_name("examples.json").read_text(encoding="utf-8")
    )


def source_for_url(url):
    """Accept only canonical public scheme pages. Reject query strings and redirects."""
    if not isinstance(url, str) or len(url) > 500:
        raise ValueError("Enter a UKRI opportunity or Wellcome funding scheme URL.")
    if re.fullmatch(r"https://www\.ukri\.org/opportunity/[a-z0-9-]+/?", url):
        return "UKRI"
    if re.fullmatch(
        r"https://wellcome\.org/research-funding/schemes/[a-z0-9-]+/?", url
    ):
        return "Wellcome"
    raise ValueError(
        "Only HTTPS call pages on www.ukri.org/opportunity/ and wellcome.org/research-funding/schemes/ are supported."
    )


def _page(url):
    if url != UKRI_INDEX:
        source_for_url(url)
    limit = 2_500_000
    start = time.monotonic()
    with requests.get(
        url, headers=HEADERS, timeout=(4, 8), allow_redirects=False, stream=True
    ) as response:
        if response.status_code != 200:
            raise ValueError(f"Funding site returned HTTP {response.status_code}.")
        if "text/html" not in response.headers.get("Content-Type", "").lower():
            raise ValueError("Funding site did not return an HTML page.")
        data = bytearray()
        for part in response.iter_content(65536):
            if len(data) + len(part) > limit or time.monotonic() - start > 15:
                raise ValueError("Funding page exceeded the size or time limit.")
            data.extend(part)
    return BeautifulSoup(bytes(data), "html.parser")


def _text(tag):
    return " ".join(tag.stripped_strings).replace("\xa0", " ").strip() if tag else ""


def _short(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(".,;") + "…"


def _labels(node):
    fields = {}
    for label in node.select("dt"):
        value = label.find_next_sibling("dd")
        if value:
            fields[_text(label).strip(": ").lower()] = value
    return fields


def _duration(prose):
    match = re.search(
        r"(?:up to|usually|maximum of|lasting|for)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(months?|years?)\b",
        prose,
        re.I,
    )
    if not match:
        return None
    value, unit = match.groups()
    words = "zero one two three four five six seven eight nine ten".split()
    count = int(value) if value.isdecimal() else words.index(value.lower())
    return count * (12 if unit.lower().startswith("year") else 1)


def _base(url, source, title):
    return dict(
        id=urlsplit(url).path.rstrip("/").split("/")[-1],
        title=title,
        source=source,
        funder=source,
        url=url,
        summary="",
        eligibility="",
        amount=None,
        currency=None,
        basis="unknown",
        amount_note="",
        duration=None,
        duration_note="",
        deadline=None,
        deadline_note="",
        status="Uncertain",
        checked=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        type="Other",
    )


def _ukri_budget(call, fields, description, page_text):
    for label, basis in (
        ("award range", "total"),
        ("maximum award", "total"),
        ("total fund", "programme"),
    ):
        value = _text(fields.get(label))
        if not value:
            continue
        call["amount_note"] = label.capitalize() + ": " + value
        if not re.fullmatch(r"£[\d,]+(?:\s*[-–]\s*£[\d,]+)?", value):
            return
        cash = [int(i.replace(",", "")) for i in re.findall(r"£([\d,]+)", value)]
        call.update(amount=max(cash), basis=basis, currency="GBP")
        if len(cash) > 1:
            call["amount_min"] = min(cash)
        if basis == "total" and re.search(
            r"full economic cost|\bFEC\b", description, re.I
        ):
            # Only derive the contribution where both the cost base and percentage are explicit.
            if call["id"] == "esrc-applicant-led-explore-awards" and re.search(
                r"ESRC will fund 80% of the FEC", page_text, re.I
            ):
                call["amount"] = round(call["amount"] * 0.8)
                if "amount_min" in call:
                    call["amount_min"] = round(call["amount_min"] * 0.8)
                call["amount_note"] += (
                    " full economic cost. Indicative ESRC contribution calculated at 80%."
                )
            else:
                call.update(amount=None, basis="unknown")
                call.pop("amount_min", None)
                call["amount_note"] += (
                    ". Verify full economic cost and funder contribution."
                )
        return
    if re.search(r"no limit to the funding", description, re.I):
        call["amount_note"] = "No fixed ceiling. Check the funder's costing rules."


def _ukri(url, soup):
    table = soup.select_one("dl.opportunity__summary")
    heading = soup.select_one("main h1")
    if not table or not heading:
        raise ValueError("UKRI page structure changed. No verified call details.")
    fields = _labels(table)
    if "opportunity status" not in fields:
        raise ValueError("UKRI status metadata missing.")
    title = re.sub(r"^Funding opportunity:\s*", "", _text(heading), flags=re.I)
    call = _base(url, "UKRI", title)
    status = _text(fields.get("opportunity status")).lower()
    call["status"] = {"open": "Open", "closed": "Closed"}.get(status, "Uncertain")
    call["funder"] = _text(fields.get("funders")) or "UKRI"
    deadline = fields.get("closing date")
    call["deadline_note"] = _text(deadline)
    tag = deadline.find("time") if deadline else None
    if tag and tag.get("datetime"):
        stamp = datetime.fromisoformat(tag["datetime"])
        if stamp.tzinfo is None and "uk time" in _text(deadline).lower():
            stamp = stamp.replace(tzinfo=UK_TIME)
        if stamp.tzinfo:
            call["deadline"] = stamp.isoformat(timespec="seconds")
            if stamp <= datetime.now(timezone.utc):
                call["status"] = "Closed"
        else:
            call["deadline"] = stamp.date().isoformat()
    elif status == "open" and "no closing date" in _text(deadline).lower():
        call["status"] = "Rolling"
    description = _text(
        soup.select_one(".single-opportunity__entry-content .description")
    )
    call["summary"] = _short(description, 1500)
    if not description:
        raise ValueError("UKRI description missing.")
    for section in soup.select(".govuk-accordion__section"):
        if "who can apply" in _text(section.select_one("h2")).lower():
            call["eligibility"] = _short(
                _text(section.select_one(".govuk-accordion__section-content")), 2400
            )
            break
    if not call["eligibility"]:
        summary = next(
            (
                h
                for h in soup.select(".description h2")
                if _text(h).lower() == "eligibility summary"
            ),
            None,
        )
        if summary:
            call["eligibility"] = _short(
                " ".join(_text(tag) for tag in summary.find_next_siblings()), 1800
            )
    duration_area = [
        h.find_next_sibling("p")
        for h in soup.select("main h3")
        if _text(h).lower() == "duration"
    ]
    duration_text = _text(duration_area[0]) if duration_area else ""
    call["duration"] = _duration(duration_text or description)
    if duration_text:
        call["duration_note"] = _short(duration_text, 280)
    _ukri_budget(call, fields, description, _text(soup.select_one("main")))
    kind = _text(fields.get("funding type")).lower()
    terms = (title + " " + kind).lower()
    for word, typ in (
        ("fellowship", "Fellowship"),
        ("network", "Networking"),
        ("equipment", "Equipment"),
        ("pilot", "Pilot"),
        ("grant", "Project"),
    ):
        if word in terms:
            call["type"] = typ
            break
    return call


def _wellcome(url, soup):
    main = soup.select_one("main")
    table = soup.select_one(".c-description-list dl")
    heading = soup.select_one("main h1")
    if not table or not heading:
        raise ValueError("Wellcome scheme structure changed. No verified call details.")
    fields = _labels(table)
    required = (
        "frequency",
        "lead applicant career stage",
        "administering organisation location",
    )
    if any(key not in fields for key in required):
        raise ValueError("Wellcome scheme metadata missing.")
    call = _base(url, "Wellcome", _text(heading))
    desc = soup.select_one('meta[name="description"]')
    call["summary"] = _short(desc.get("content", ""), 1000) if desc else ""
    call["eligibility"] = (
        ". ".join(
            f"{key.capitalize()}: {_text(fields[key])}"
            for key in (*required[1:], "coapplicants")
            if key in fields
        )
        + "."
    )
    lead = next(
        (
            h
            for h in main.select("h3")
            if "lead applicant career stage and experience" in _text(h).lower()
        ),
        None,
    )
    if lead and (panel := lead.find_parent(class_="c-accordion-item")):
        call["eligibility"] += " " + _short(_text(panel), 1600)
    call["duration_note"] = _text(fields.get("funding duration"))
    call["duration"] = _duration(call["duration_note"])
    call["amount_note"] = _short(_text(fields.get("funding amount")), 650)
    call["deadline_note"] = _text(fields["frequency"])
    if re.search(r"accepted year-round|apply anytime", call["deadline_note"], re.I):
        # Cross-check the page's separate application timeline. Closed rounds also appear on the page.
        dates = {
            _text(h): _text(h.parent.parent)
            for h in main.select("h3.c-timeline__item-title")
        }
        opening = (
            dates.get("Applications open", "").removesuffix("Applications open").strip()
        )
        if (
            re.search(r"no deadline", dates.get("Application deadline", ""), re.I)
            and opening
        ):
            try:
                if (
                    datetime.strptime(opening, "%d %B %Y").date()
                    <= datetime.now(UK_TIME).date()
                ):
                    call["status"] = "Rolling"
            except ValueError:
                pass
    call["type"] = "Project" if "discovery" in call["id"] else "Fellowship"
    return call


def fetch_url(url):
    source = source_for_url(url)
    canonical = url.rstrip("/") + ("/" if source == "UKRI" else "")
    soup = _page(canonical)
    return _ukri(canonical, soup) if source == "UKRI" else _wellcome(canonical, soup)


def _ukri_urls():
    soup = _page(UKRI_INDEX)
    links = [a.get("href", "") for a in soup.select("a.ukri-funding-opp__link")]
    if not links:
        raise ValueError("Funding Finder returned no recognisable call links.")
    safe = [
        url
        for url in links
        if re.fullmatch(r"https://www\.ukri\.org/opportunity/[a-z0-9-]+/", url)
    ]
    if not safe:
        raise ValueError("Funding Finder returned no supported call links.")
    return safe[:MAX_NEW_UKRI]


def _retrieve_group(name):
    failures = []
    if name == "UKRI":
        urls = [UKRI + slug + "/" for slug in UKRI_WATCH]
        try:
            urls.extend(_ukri_urls())
        except (requests.RequestException, ValueError) as exc:
            failures.append(f"Funding Finder index: {_error(exc)}")
    else:
        urls = [WELLCOME + slug for slug in WELLCOME_WATCH]
    calls = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {url: pool.submit(fetch_url, url) for url in dict.fromkeys(urls)}
        for url, job in jobs.items():
            try:
                calls.append(job.result())
            except (requests.RequestException, ValueError) as exc:
                failures.append(
                    f"{urlsplit(url).path.rstrip('/').split('/')[-1]}: {_error(exc)}"
                )
    return name, calls, " ".join(failures)


def _error(exc):
    if isinstance(exc, requests.RequestException):
        return f"Network request failed ({type(exc).__name__})."
    return str(exc)


def fetch_sources():
    """Yield (source, parsed records, partial/total retrieval error or empty string)."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        yield from pool.map(_retrieve_group, ("UKRI", "Wellcome"))
