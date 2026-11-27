"""Discover UK charitable schemes and Templeton grant rounds from publisher directories."""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

import funding

LEVER = "Leverhulme Trust"
TEMPLE = "John Templeton Foundation"
NUFF = "Nuffield Foundation"
CATALOG = {
    LEVER: "The Trust’s schemes directory, with application windows, funding terms and individual scheme criteria.",
    TEMPLE: "The general Online Funding Inquiry calendar and competitions outside the archived competition section.",
    NUFF: "The Foundation’s published research funding opportunities and individual fund pages.",
}
DIRECTORIES = {
    LEVER: "https://www.leverhulme.ac.uk/schemes-at-a-glance",
    TEMPLE: "https://www.templeton.org/grants/grant-calendar",
    NUFF: "https://www.nuffieldfoundation.org/funding-for-research",
}
COMPETITIONS = "https://www.templeton.org/internal-funding-competitions"
LIMITS = {"quick": 4, "standard": 12, "deep": 32}
SCHEME_PATHS = {
    LEVER: r"/[a-z0-9-]+",
    NUFF: r"/funding-for-research/[a-z0-9-]+",
    TEMPLE: r"/(?:internal-competit?ion-fund|internal-competiton-fund)/[a-z0-9-]+",
}


def _safe_link(name, href):
    url = urljoin(DIRECTORIES[name], href or "")
    parsed = urlsplit(url)
    if (
        href
        and parsed.scheme == "https"
        and parsed.netloc == urlsplit(DIRECTORIES[name]).netloc
        and not parsed.query
        and not parsed.fragment
        and re.fullmatch(SCHEME_PATHS[name], parsed.path.rstrip("/"))
    ):
        return url
    return None


def _read(url, name, *, allow_one_redirect=True):
    if (
        url not in (DIRECTORIES[name], COMPETITIONS if name == TEMPLE else None)
        and _safe_link(name, url) != url
    ):
        raise ValueError("Unsupported scheme URL.")
    with requests.get(
        url, headers=funding.HEADERS, timeout=(4, 8), stream=True, allow_redirects=False
    ) as response:
        if response.is_redirect and allow_one_redirect:
            target = _safe_link(
                name, urljoin(url, response.headers.get("Location", ""))
            )
            if target:
                return _read(target, name, allow_one_redirect=False)
        if (
            response.status_code != 200
            or "text/html" not in response.headers.get("Content-Type", "").lower()
        ):
            raise ValueError(
                f"Expected a scheme page, received HTTP {response.status_code}."
            )
        started = time.monotonic()
        raw = bytearray()
        for block in response.iter_content(65536):
            raw.extend(block)
            if len(raw) > 2_500_000 or time.monotonic() - started > 16:
                raise ValueError("Scheme page exceeded the size or time limit.")
    return BeautifulSoup(bytes(raw), "html.parser")


def _new(name, url, title):
    c = funding._base(url, name, title)
    c["id"] = (
        {LEVER: "leverhulme", NUFF: "nuffield", TEMPLE: "jtf"}[name] + "-" + c["id"]
    )
    c["type"] = (
        "Fellowship"
        if "fellowship" in title.lower()
        else ("Project" if re.search(r"grant|fund|project", title, re.I) else "Other")
    )
    return c


def _set_money(c, note):
    c["amount_note"] = note
    text = note.lower().replace(",", "").strip()
    if "programme" in text or "total funding budget" in text:
        c["basis"] = "programme"
        return
    amount = r"£(\d+(?:\.\d+)?)(?:\s*(million|m|k))?"
    m = re.fullmatch(
        r"(?:up to\s+)?"
        + amount
        + r"(?:\s*(?:to|–|-)\s*"
        + amount
        + r")?(?: (per year|per annum))?",
        text,
    )
    if m:

        def value(number, unit):
            return round(
                float(number)
                * {"million": 1000000, "m": 1000000, "k": 1000, None: 1}[unit]
            )

        low = value(m[1], m[2])
        high = value(m[3], m[4]) if m[3] else low
        c.update(amount=high, currency="GBP", basis="annual" if m[5] else "total")
        if m[3]:
            c["amount_min"] = low


def _set_duration(c, note):
    c["duration_note"] = note
    m = re.fullmatch(
        r"(?:up to\s+)?(?:\d+\s+(?:to|or)\s+)?(\d+)\s+(years?|months?)",
        note.strip(),
        re.I,
    )
    if m:
        c["duration"] = int(m[1]) * (12 if m[2].lower().startswith("year") else 1)


def _iso_date(text):
    m = re.search(r"\b(\d{1,2} [A-Za-z]+ 20\d{2})\b", text)
    if m:
        try:
            return datetime.strptime(m[1], "%d %B %Y").date().isoformat()
        except ValueError:
            pass
    return None


def _lever_rows(soup):
    records = []
    for row in soup.select(".view-schemes-at-a-glance .views-row"):
        link = row.select_one(".views-field-title a[href]")
        url = _safe_link(LEVER, link.get("href")) if link else None
        if not url:
            continue

        def field(tag):
            return funding._text(
                row.select_one(f".views-field-field-{tag} .field-content")
            )

        c = _new(LEVER, url, funding._text(link))
        c["summary"] = field("listing-text")
        _set_money(c, field("listing-value"))
        _set_duration(c, field("listing-duration"))
        closing = row.select_one(".views-field-field-closing-date time[datetime]")
        terms = row.select(
            ".views-field-field-closing-date, .views-field-field-next-round-opens"
        )
        c["deadline_note"] = " ".join(funding._text(t) for t in terms)
        closed = "scheme-closed" in row.get("class", [])
        c["status"] = "Closed" if closed else "Uncertain"
        if closing:
            stamp = datetime.fromisoformat(closing["datetime"].replace("Z", "+00:00"))
            if stamp.tzinfo:
                c["deadline"] = stamp.isoformat(timespec="seconds")
                c["status"] = (
                    "Closed"
                    if closed or stamp <= datetime.now(timezone.utc)
                    else "Open"
                )
        if not closed and re.search(
            r"welcome at any time.{0,20}no deadline", funding._text(row), re.I
        ):
            c.update(
                status="Rolling",
                deadline_note="Outline applications are welcome at any time.",
            )
        records.append(c)
    if not records:
        raise ValueError("Leverhulme scheme directory layout unrecognised.")
    return records


def _nuff_rows(soup):
    records = []
    for card in soup.select(".fund-card"):
        link = card.select_one("a[href]")
        url = _safe_link(NUFF, link.get("href")) if link else None
        title = funding._text(card.select_one(".fund-card-title"))
        if not url or not title:
            continue
        c = _new(NUFF, url, title)
        c["summary"] = funding._text(card.select_one(".fund-card-description"))
        status = funding._text(card.select_one(".fund-card-tag")).lower()
        c["status"] = {"open": "Open", "closed": "Closed"}.get(status, "Uncertain")
        for li in card.select(".fund-card-meta li"):
            val = funding._text(li)
            if "deadline" in val.lower():
                c["deadline_note"] = val
                c["deadline"] = _iso_date(val)
            elif "£" in val:
                _set_money(c, val)
            elif re.search(r"\b(years?|months?)\b", val, re.I):
                _set_duration(c, val)
        records.append(c)
    if not records:
        raise ValueError("Nuffield funding directory layout unrecognised.")
    return records


def _temple_cycle(soup):
    main = soup.select_one("main")
    table = soup.select_one("main table.gc-table")
    if not main or not table:
        raise ValueError("Templeton inquiry calendar layout unrecognised.")
    title = re.search(r"\b(20\d\d) Cycle Dates", funding._text(table), re.I)
    row = next(
        (
            tr
            for tr in table.select("tr")
            if funding._text(tr.find("td")).lower() == "ofi deadline"
        ),
        None,
    )
    if not title or row is None or len(row.select("td")) < 2:
        raise ValueError(
            "Templeton calendar has no identifiable initial inquiry deadline."
        )
    c = _new(
        TEMPLE,
        DIRECTORIES[TEMPLE],
        f"John Templeton Foundation general funding cycle {title[1]}",
    )
    c["id"] += "-" + title[1]
    c["summary"] = (
        "General funding cycle for submitting an initial Online Funding Inquiry to the John Templeton Foundation."
    )
    c["deadline_note"] = funding._text(row.select("td")[1])
    # The calendar supplies stage and timing evidence, but no individual applicant criteria.
    date_match = re.search(r"([A-Za-z]+ \d{1,2}, 20\d{2})", c["deadline_note"])
    if date_match:
        stamp = datetime.strptime(date_match[1], "%B %d, %Y")
        c["deadline"] = stamp.date().isoformat()
        tm = re.search(r"(\d{1,2}:\d{2} [AP]M) (EDT|EST)\b", c["deadline_note"], re.I)
        if tm:
            clock = datetime.strptime(tm[1].upper(), "%I:%M %p").time()
            stamp = datetime.combine(
                stamp.date(),
                clock,
                tzinfo=timezone(timedelta(hours=-4 if tm[2].upper() == "EDT" else -5)),
            )
            c["deadline"] = stamp.isoformat(timespec="seconds")
    words = funding._text(main).lower()
    if (
        "not accepting new requests" in words
        or c["deadline"]
        and c["deadline"][:10] < datetime.now(timezone.utc).date().isoformat()
    ):
        c["status"] = "Closed"
    elif re.search(
        r"now accepting (?:new |online )?(?:funding inquiries|requests)|(?:ofi|inquiry) (?:form|window) is (?:now )?open",
        words,
    ):
        c["status"] = "Open"
    return c


def _temple_competitions(soup):
    main = soup.select_one("main")
    if (
        not main
        or "funding competitions" not in funding._text(main.select_one("h1")).lower()
    ):
        raise ValueError("Templeton funding competition directory layout unrecognised.")
    records = []
    for item in main.select(".fund-posts .post-teaser"):
        group = item.find_parent(class_="fund-posts")
        group_heading = funding._text(group.select_one(".content-wrap > :first-child"))
        if "fund-previous" in group.get(
            "class", []
        ) or group_heading.lower().startswith("closed"):
            continue
        a = item.select_one(".link a[href]")
        url = _safe_link(TEMPLE, a.get("href")) if a else None
        title = funding._text(item.select_one(".big-title"))
        if url and title:
            c = _new(TEMPLE, url, title)
            c["summary"] = title
            c["deadline_note"] = funding._text(item.select_one(".small-title"))
            c["status"] = (
                "Open" if re.search(r"^open\b", group_heading, re.I) else "Uncertain"
            )
            records.append(c)
    return records


def _details(call):
    name = call["source"]
    soup = _read(call["url"], name)
    if name == LEVER:
        body = soup.select_one("article.grant-scheme")
        if not body:
            raise ValueError("Leverhulme scheme detail layout unrecognised.")
        for label in body.select(".field--name-field-title"):
            if re.fullmatch(
                r"Eligibility|Who (?:can|may) apply\??", funding._text(label), re.I
            ):
                call["eligibility"] = funding._short(funding._text(label.parent), 2000)
                break
    elif name == NUFF:
        heading = next(
            (
                h
                for h in soup.select("h2,h3,h4")
                if re.fullmatch(r"Who can apply\??|Eligibility", funding._text(h), re.I)
            ),
            None,
        )
        faq = next(
            (
                button
                for button in soup.select(".accordion-item button")
                if re.match(r"Who can apply", funding._text(button), re.I)
            ),
            None,
        )
        if faq:
            call["eligibility"] = funding._short(funding._text(faq.parent), 1400)
        if heading:
            excerpts = []
            for tag in heading.find_next_siblings():
                if tag.name in ("h2", "h3", "h4"):
                    break
                if tag.name in ("p", "ul", "ol"):
                    excerpts.append(funding._text(tag))
            if excerpts:
                call["eligibility"] = funding._short(" ".join(excerpts), 1800)
    else:
        desc = soup.select_one('meta[name="description"]')
        if desc and desc.get("content"):
            call["summary"] = funding._short(desc["content"], 1000)
    return call


def fetch(name, depth, query=""):
    """Return source, checked call records, and any partial retrieval failures."""
    errors = []
    network_errors = (requests.RequestException, ValueError)
    calls = []
    try:
        soup = _read(DIRECTORIES[name], name)
        if name == LEVER:
            calls = _lever_rows(soup)
        elif name == NUFF:
            calls = _nuff_rows(soup)
        else:
            calls.append(_temple_cycle(soup))
    except network_errors as exc:
        errors.append(funding._error(exc))
    if name == TEMPLE:
        try:
            calls.extend(_temple_competitions(_read(COMPETITIONS, name)))
        except network_errors as exc:
            errors.append(f"Competition directory: {funding._error(exc)}")
    terms = re.findall(r"[a-z]{3,}", query.casefold())

    def priority(c):
        body = (c["title"] + " " + c["summary"]).casefold()
        return c["status"] != "Closed", sum(term in body for term in terms)

    calls = sorted(calls, key=priority, reverse=True)[: LIMITS[depth]]
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [
            (c, pool.submit(_details, c))
            for c in calls
            if c["url"] != DIRECTORIES[TEMPLE]
        ]
        for c, job in jobs:
            try:
                job.result()
            except network_errors as exc:
                errors.append(f"{c['title']}: {funding._error(exc)}")
    return name, calls, " ".join(errors)
