"""Dutch Research Council (NWO) paginated national and joint research calls."""

import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import requests

import funding

SOURCE = "Dutch Research Council (NWO)"
CATALOG = {
    SOURCE: "Open and rolling national and joint research calls from the Dutch Research Council, including first-stage applications."
}
INDEX = "https://www.nwo.nl/en/calls"
PATH = re.compile(r"/en/calls/[\w%-]+(?:/[\w%-]+)*/?", re.ASCII)
PAGES = {"quick": 1, "standard": 4, "deep": 25}
DETAILS = {"quick": 5, "standard": 12, "deep": 30}


def _page(url, params=None):
    if url != INDEX and not re.fullmatch(
        r"https://www\.nwo\.nl" + PATH.pattern, url, re.ASCII
    ):
        raise ValueError("Unsupported NWO call address.")
    with requests.get(
        url,
        params=params,
        headers=funding.HEADERS,
        timeout=(4, 9),
        allow_redirects=False,
        stream=True,
    ) as response:
        if response.status_code != 200 or "text/html" not in response.headers.get(
            "Content-Type", ""
        ):
            raise ValueError(
                f"NWO returned HTTP {response.status_code} or an unexpected format."
            )
        data = bytearray()
        started = time.monotonic()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > 3_000_000 or time.monotonic() - started > 15:
                raise ValueError("NWO page exceeded request limits.")
    return BeautifulSoup(bytes(data), "html.parser")


def _listing(soup):
    index = soup.select_one(".view-calls")
    if index is None:
        raise ValueError("NWO calls directory layout unrecognised.")
    found = re.search(r"\b([0-9,]+) results?\b", funding._text(index), re.I)
    if not found:
        raise ValueError("NWO result count missing.")
    total = int(found[1].replace(",", ""))
    cards = index.select(".card__info")
    if total and not cards:
        raise ValueError("NWO returned no readable call cards.")
    records = []
    for card in cards:
        link = card.select_one("h3 a[href]")
        if not link or not PATH.fullmatch(link["href"]):
            continue
        fields = {}
        for row in card.select(".labels li"):
            label = funding._text(row.select_one("span"))
            if label:
                fields[label] = funding._text(row).removeprefix(label).strip()
        # NWO also lists umbrella programmes and advance notices in its calls index.
        status = fields.get("Status", "").casefold()
        normalized = {
            "continuous": "Rolling",
            "open": "Open",
            "open for applications": "Open",
            "open for pre-proposals": "Open",
            "open for letter of intent": "Open",
        }.get(status)
        if normalized is None:
            continue
        url = urljoin(INDEX, link["href"])
        c = funding._base(url, SOURCE, funding._text(link))
        c.update(
            id="nwo-" + hashlib.sha256(url.encode()).hexdigest()[:20],
            status=normalized,
            summary=funding._text(card.find("p")),
            type="Project",
        )
        if "fellowship" in c["title"].casefold():
            c["type"] = "Fellowship"
        if "Budget" in fields:
            c["amount_note"] = (
                "Call budget: "
                + fields["Budget"]
                + ". Per-award amount requires confirmation."
            )
            c["basis"] = "programme"
            c["currency"] = "EUR" if "€" in fields["Budget"] else None
        # Early-stage dates matter for eligibility to submit a new proposal.
        dated = [
            (k, v) for k, v in fields.items() if k.lower().startswith("closing date")
        ]
        c["deadline_note"] = " · ".join(f"{k}: {v}" for k, v in dated)
        dates = []
        for _, val in dated:
            m = re.match(r"(\d{1,2} [A-Za-z]+ 20\d{2})\b", val)
            if m:
                try:
                    dates.append(datetime.strptime(m[1], "%d %B %Y").date().isoformat())
                except ValueError:
                    pass
        if dates and len(dates) == len(dated):
            c["deadline"] = min(dates)
        records.append(c)
    return records, total, len(cards)


def _enrich(call):
    page = _page(call["url"])
    if not page.select_one("main h1"):
        raise ValueError("NWO detail page layout unrecognised.")
    for heading in page.select("main h2.accordion-heading"):
        if funding._text(heading).casefold() == "who can apply":
            panel = heading.parent.select_one(
                ".accordion-collapse, .accordion-body, .collapse"
            )
            if panel:
                call["eligibility"] = funding._short(funding._text(panel), 2000)
            break


def fetch(name, depth, query=""):
    errors = []
    records = []

    def read_page(page):
        # Public directory facet values for applications, continuous, letters of intent and pre-proposals.
        filters = {
            f"f[{i}]": f"calls_bw_call_status:{code}"
            for i, code in enumerate((1866, 1868, 62163, 62164))
        }
        return _listing(_page(INDEX, filters | {"page": page}))

    try:
        first, total, per_page = read_page(0)
    except (ValueError, requests.RequestException) as e:
        return name, [], funding._error(e)
    records.extend(first)
    pages = min(PAGES[depth], (total + per_page - 1) // per_page) if per_page else 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        pending = [(page, pool.submit(read_page, page)) for page in range(1, pages)]
        for page, job in pending:
            try:
                records.extend(job.result()[0])
            except (ValueError, requests.RequestException) as e:
                errors.append(f"Page {page + 1}: {funding._error(e)}")
        records = list({c["id"]: c for c in records}.values())
        active = [c for c in records if c["status"] in ("Open", "Rolling")]
        jobs = [(c, pool.submit(_enrich, c)) for c in active[: DETAILS[depth]]]
        for c, job in jobs:
            try:
                job.result()
            except (ValueError, requests.RequestException) as e:
                errors.append(f"{c['title'][:45]}: {funding._error(e)}")
    return name, records, " ".join(errors)
