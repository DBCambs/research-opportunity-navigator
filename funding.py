"""Bounded UK funding-directory adapters, with a fixed publisher allowlist."""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit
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
WELLCOME_INDEX = WELLCOME.rstrip("/")
DEMENTIA_INDEX = "https://www.dementiaresearcher.nihr.ac.uk/funding-calls/"
DEMENTIA_SOURCE = "Dementia Researcher"
GOV_SOURCE = "GOV.UK Find a Grant"
GOV_INDEX = (
    "https://www.find-government-grants.service.gov.uk/grants?searchTerm=research"
)
CATALOG = {
    "UKRI": "Open UKRI Funding Finder listings across research councils and Innovate UK, plus two watched applicant-led schemes.",
    "Wellcome": "The current Wellcome funding scheme directory, including scheme partners and their application guidance.",
    GOV_SOURCE: "UK government departments and agencies. Searches the public funding directory for 'research'.",
    DEMENTIA_SOURCE: "Curated dementia and related research funding from multiple funders, published by Dementia Researcher on the NIHR domain.",
}
LIMITS = {
    "quick": {GOV_SOURCE: 10, "UKRI": 6, "Wellcome": 3, DEMENTIA_SOURCE: 8},
    "standard": {GOV_SOURCE: 30, "UKRI": 24, "Wellcome": 12, DEMENTIA_SOURCE: 30},
    "deep": {GOV_SOURCE: 150, "UKRI": 150, "Wellcome": 60, DEMENTIA_SOURCE: 120},
}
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
    if (
        url not in (UKRI_INDEX, WELLCOME_INDEX, DEMENTIA_INDEX, GOV_INDEX)
        and not (
            re.fullmatch(
                re.escape(GOV_INDEX) + r"&skip=[0-9]{1,3}&limit=10&page=[0-9]{1,2}", url
            )
        )
        and not re.fullmatch(
            r"https://www\.ukri\.org/opportunity/page/[1-9][0-9]?/\?filter_status%5B0%5D=open",
            url,
        )
    ):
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
            for key in (*required, "coapplicants")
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
    call["deadline_note"] = _text(fields.get("frequency"))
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
    if call["id"] == "wellcome-discovery-awards":
        call["type"] = "Project"
    elif "fellow" in call["title"].lower() or call["id"] in WELLCOME_WATCH:
        call["type"] = "Fellowship"
    return call


def fetch_url(url):
    source = source_for_url(url)
    canonical = url.rstrip("/") + ("/" if source == "UKRI" else "")
    soup = _page(canonical)
    return _ukri(canonical, soup) if source == "UKRI" else _wellcome(canonical, soup)


def _ukri_urls(limit):
    """Walk numbered open-results pages until the requested cap or the last page."""
    urls = {}
    page_number = 1
    while len(urls) < limit:
        url = (
            UKRI_INDEX
            if page_number == 1
            else f"{UKRI}page/{page_number}/?filter_status%5B0%5D=open"
        )
        try:
            soup = _page(url)
            before = len(urls)
            for a in soup.select("a.ukri-funding-opp__link[href]"):
                href = a["href"]
                if re.fullmatch(
                    r"https://www\.ukri\.org/opportunity/[a-z0-9-]+/", href
                ):
                    urls[href] = None
                if len(urls) == limit:
                    break
            if len(urls) == before:
                raise ValueError(
                    "Funding Finder returned no new recognisable call links."
                )
            if not soup.select_one("a.next.page-numbers"):
                break
            page_number += 1
        except (requests.RequestException, ValueError) as exc:
            return urls, [f"Funding Finder page {page_number}: {_error(exc)}"]
    return urls, []


def _wellcome_directory(limit):
    soup = _page(WELLCOME_INDEX)
    cards = {}
    for card in soup.select("article.c-text-card--scheme"):
        link = card.select_one("h3 a[href]")
        if link is None:
            continue
        url = urljoin(WELLCOME_INDEX, link["href"])
        if re.fullmatch(
            r"https://wellcome\.org/research-funding/schemes/[a-z0-9-]+", url
        ):
            cards[url] = _text(card.select_one(".c-text-card__status"))
        if len(cards) == limit:
            break
    if not cards:
        raise ValueError("Wellcome directory returned no recognisable scheme cards.")
    return cards


def _directory_status(call, status):
    """Wellcome lists partner rounds with various dates, and archived closed calls."""
    label = status.casefold()
    if label == "closed to applications":
        call["status"] = "Closed"
    elif label == "open to applications" and call["status"] == "Uncertain":
        call["status"] = "Open"
    if status and call["status"] != "Rolling":
        call["deadline_note"] = status
    return call


def _dementia_records(soup, limit):
    """Use directory evidence only. Display dates can differ from funder deadlines."""
    listing = soup.select_one("#calls-list")
    if listing is None:
        raise ValueError("Dementia Researcher funding list unavailable.")
    calls = {}
    for row in listing.select("li"):
        link = row.select_one("a[href]")
        title = _text(link)
        url = link.get("href", "") if link else ""
        if not title or not re.fullmatch(
            r"https://www\.dementiaresearcher\.nihr\.ac\.uk/funding/[a-z0-9-]+/", url
        ):
            continue
        call = _base(url, DEMENTIA_SOURCE, title)
        call["id"] = "dementia-researcher-" + call["id"]
        call["summary"] = _short(_text(row.select_one("p")), 1800)
        funders = list(
            dict.fromkeys(_text(node) for node in row.select(".single-funder"))
        )
        call["funder"] = ", ".join(funders) or "Funder unconfirmed"
        call["deadline_note"] = (
            "Directory listing. Confirm the deadline and current availability with the funder."
        )
        summary = call["summary"]
        closing = re.search(
            r"\b(?:closes?|closing date|deadline|due)\s*:?\s*(\d{1,2} [A-Za-z]+ 20\d{2})",
            summary,
            re.I,
        )
        if closing:
            for fmt in ("%d %B %Y", "%d %b %Y"):
                try:
                    day = datetime.strptime(closing[1], fmt).date()
                except ValueError:
                    continue
                call["deadline"] = day.isoformat()
                call["deadline_note"] = (
                    f"Directory summary: {closing[0]}. Check funder guidance for time and application stage."
                )
                if day < datetime.now(UK_TIME).date():
                    call["status"] = "Closed"
                break
        elif re.search(r"\brolling (?:call|applications?)\b", summary, re.I):
            call["status"] = "Rolling"
            call["deadline_note"] = (
                "The directory describes rolling applications. Confirm submission arrangements with the funder."
            )
        title_lower = title.casefold()
        for term, category in (
            ("fellowship", "Fellowship"),
            ("pilot", "Pilot"),
            ("equipment", "Equipment"),
            ("travel", "Networking"),
            ("project grant", "Project"),
        ):
            if term in title_lower:
                call["type"] = category
                break
        calls[url] = call
        if len(calls) == limit:
            break
    if not calls:
        raise ValueError("Dementia Researcher returned no recognisable grant listings.")
    return list(calls.values())


def _gov_date(field):
    stamp = field.find("time") if field else None
    value = str(stamp.get("datetime", "")) if stamp else ""
    if not re.fullmatch(r"-?[0-9]{1,14}", value):
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1000, timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def _gov_record(row, link):
    url = urljoin(GOV_INDEX, link["href"])
    call = _base(url, GOV_SOURCE, _text(link))
    call["id"] = "gov-grant-" + call["id"]
    fields = _labels(row)
    call["funder"] = _text(fields.get("funding organisation")) or "Funder unconfirmed"
    call["summary"] = _short(_text(row.find("p")), 1500)
    call["eligibility"] = ". ".join(
        f"{key.capitalize()}: {_text(fields[key])}"
        for key in ("who can apply", "location")
        if _text(fields.get(key))
    )
    # Present the funder's qualifications alongside the coarse applicant-type label.
    requirements = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", call["summary"])
        if re.search(r"\b(?:must|may only apply|can only apply)\b", sentence, re.I)
    ]
    if requirements:
        call["eligibility"] = (
            call["eligibility"] + ". " + " ".join(requirements)
        ).strip(". ")
    amount = _text(fields.get("how much you can get"))
    # Portal records can use indicative ranges even for schemes without an award ceiling.
    if re.search(
        r"no limit|no (?:upper|maximum)|example|indicative|per year|per annum|annual",
        call["summary"] + " " + amount,
        re.I,
    ):
        call["amount_note"] = (
            "Check award terms in the linked listing. Figures may be illustrative, annual or uncapped."
        )
    else:
        call["amount_note"] = amount
        match = re.fullmatch(r"From £([0-9,]+) to £([0-9,]+)", amount, re.I)
        if match:
            call.update(
                amount_min=int(match[1].replace(",", "")),
                amount=int(match[2].replace(",", "")),
                currency="GBP",
                basis="total",
            )
    opens = _gov_date(fields.get("opening date"))
    closes = _gov_date(fields.get("closing date"))
    if re.search(
        r"no (?:known |fixed )?(?:closing date|deadline)|no known closure date|rather than a known closure date",
        call["summary"],
        re.I,
    ):
        call["deadline_note"] = (
            "The summary qualifies the published closing date. Confirm the current deadline with the funder."
        )
    elif closes:
        call["deadline"] = closes.isoformat(timespec="seconds")
        call["deadline_note"] = "Closing date shown by GOV.UK: " + _text(
            fields["closing date"]
        )
        now = datetime.now(timezone.utc)
        if closes <= now:
            call["status"] = "Closed"
        elif opens and opens <= now:
            call["status"] = "Open"
    return call


def _gov_records(limit):
    calls, failures = {}, []
    for page in range(1, (limit + 9) // 10 + 1):
        url = (
            GOV_INDEX
            if page == 1
            else GOV_INDEX + f"&skip={(page - 1) * 10}&limit=10&page={page}"
        )
        try:
            soup = _page(url)
            before = len(calls)
            for link in soup.select('main li h2 a[href^="/grants/"]'):
                if not re.fullmatch(r"/grants/[a-z0-9-]+", link["href"]):
                    continue
                call = _gov_record(link.find_parent("li"), link)
                calls[call["id"]] = call
                if len(calls) == limit:
                    break
            if len(calls) == before:
                if re.search(r"\b0\s+results?\b", _text(soup.title), re.I):
                    break
                raise ValueError(
                    "Find a Grant listing layout changed or pagination repeated."
                )
            if not any(
                "next" in _text(a).lower() for a in soup.select(".moj-pagination__link")
            ):
                break
        except (requests.RequestException, ValueError) as exc:
            failures.append(f"Find a Grant page {page}: {_error(exc)}")
            break
    return GOV_SOURCE, list(calls.values()), " ".join(failures)


def _error(exc):
    if isinstance(exc, requests.RequestException):
        return f"Network request failed ({type(exc).__name__})."
    return str(exc)


def fetch_group(name, depth="standard", query=""):
    """Return a source name, canonical records and any partial-retrieval error."""
    limit = LIMITS[depth][name]
    failures = []
    if name == GOV_SOURCE:
        return _gov_records(limit)
    if name == DEMENTIA_SOURCE:
        try:
            return name, _dementia_records(_page(DEMENTIA_INDEX), limit), ""
        except (requests.RequestException, ValueError) as exc:
            return name, [], _error(exc)
    if name == "UKRI":
        listed, failures = _ukri_urls(limit)
        urls = dict.fromkeys([*(UKRI + slug + "/" for slug in UKRI_WATCH), *listed], "")
    else:
        try:
            urls = _wellcome_directory(limit)
        except (requests.RequestException, ValueError) as exc:
            failures.append(f"Wellcome directory: {_error(exc)}")
            urls = dict.fromkeys((WELLCOME + slug for slug in WELLCOME_WATCH), "")
    calls = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {url: pool.submit(fetch_url, url) for url in urls}
        for url, job in jobs.items():
            try:
                call = job.result()
                calls.append(
                    _directory_status(call, urls[url]) if name == "Wellcome" else call
                )
            except (requests.RequestException, ValueError) as exc:
                failures.append(
                    f"{urlsplit(url).path.rstrip('/').split('/')[-1]}: {_error(exc)}"
                )
    return name, calls, " ".join(failures)


def fetch_sources():
    """Original two-source, quick refresh interface for existing callers."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        yield from pool.map(
            lambda name: fetch_group(name, "quick"), ("UKRI", "Wellcome")
        )
