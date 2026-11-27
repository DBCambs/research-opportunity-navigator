"""Public, credential-free, multi-agency grant search services."""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

import funding


EU = "EU Funding & Tenders"
US = "Grants.gov"
CATALOG = {
    EU: "EU grant topics and competitive calls issued by EU-funded projects. Optional public search keywords.",
    US: "Posted US federal grants and cooperative agreements across agencies. Optional public search keywords.",
}
LIMITS = {
    EU: {"quick": 20, "standard": 80, "deep": 2000},
    US: {"quick": 10, "standard": 40, "deep": 2000},
}
EU_SEARCH = "https://api.tech.ec.europa.eu/search-api/prod/rest/search"
EU_TOPIC = "https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/topic-details/"
US_API = "https://api.grants.gov/v1/api/"
US_TOPIC = "https://www.grants.gov/search-results-detail/"
ERRORS = (ValueError, TypeError, KeyError, requests.RequestException)


def _post(url, **kwargs):
    """Send only to these official endpoints. Bound decoded bytes and response time."""
    start = time.monotonic()
    with requests.post(
        url,
        headers=funding.HEADERS,
        timeout=(4, 12),
        allow_redirects=False,
        stream=True,
        **kwargs,
    ) as response:
        if response.status_code != 200:
            raise ValueError(f"Portal returned HTTP {response.status_code}.")
        data = bytearray()
        for part in response.iter_content(65536):
            if len(data) + len(part) > 12_000_000 or time.monotonic() - start > 30:
                raise ValueError("Portal response exceeded the size or time limit.")
            data.extend(part)
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError("Unrecognised portal response.")
    return result


def _plain(html, limit):
    if not html or not isinstance(html, str):
        return ""
    node = BeautifulSoup(html, "html.parser")
    return funding._short(" ".join(node.stripped_strings), limit)


def _first(meta, name):
    values = meta.get(name)
    return values[0] if isinstance(values, list) and values else ""


def _eu_conditions(html):
    if not html:
        return ""
    doc = BeautifulSoup(html, "html.parser")
    pieces = []
    for h in doc.find_all(["h3", "h4", "h5"]):
        heading = h.get_text(" ", strip=True)
        if "eligib" in heading.casefold():
            body = h.find_next_sibling()
            if body and body.name not in {"h3", "h4", "h5"}:
                pieces.append(heading + ". " + body.get_text(" ", strip=True))
    return funding._short(" ".join(pieces), 2200)


def _eu_third_party(meta, hit):
    # Several project-issued calls can belong to the same EU topic. The
    # competitive-call record number, rather than its parent topic, identifies it.
    identifier = str(_first(meta, "callccm2Id"))
    title = _first(meta, "callTitle") or _first(meta, "caName")
    if not re.fullmatch(r"[0-9]{1,15}", identifier) or not title:
        raise ValueError("Missing EU competitive call ID or title.")
    url = (
        "https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/competitive-calls-cs/"
        + identifier
    )
    call = funding._base(url, EU, title)
    project = _first(meta, "projectAcronym") or _first(meta, "projectName")
    call.update(
        id="eu-third-party-" + identifier,
        funder="EU-funded project" + (f" · {project}" if project else ""),
        currency="EUR",
        status="Open",
        type="Other",
    )
    sections = [
        _first(meta, key)
        for key in ("description", "furtherInformation", "beneficiaryAdministration")
    ]
    call["summary"] = next(
        (text for value in sections if (text := _plain(value, 1500))), ""
    ) or _plain(hit.get("summary"), 1500)
    call["duration_note"] = _plain(_first(meta, "duration"), 400)
    evidence = []
    for section in sections:
        if not section:
            continue
        doc = BeautifulSoup(section, "html.parser")
        for paragraph in doc.find_all(["li", "p"]):
            text = paragraph.get_text(" ", strip=True)
            if len(text) > 38 and re.search(
                r"eligib(?:le|ility)|(?:applicants?|proposers?) must|may (?:apply|submit)|who can (?:apply|submit)",
                text,
                re.I,
            ):
                evidence.append(text)
    call["eligibility"] = funding._short(" ".join(dict.fromkeys(evidence)), 2000)
    times = sorted(
        datetime.fromisoformat(v.replace("Z", "+00:00"))
        for v in meta.get("deadlineDate", [])
        if v
    )
    if times:
        if any(x.tzinfo is None for x in times):
            raise ValueError("Unrecognised competitive call deadline timezone.")
        future = [value for value in times if value > datetime.now(timezone.utc)]
        selected = future[0] if future else times[-1]
        call["status"] = "Open" if future else "Closed"
        call["deadline"] = selected.isoformat(timespec="seconds")
        call["deadline_note"] = "Portal submission cutoff(s): " + ", ".join(
            t.isoformat(timespec="minutes") for t in times
        )
    return call


def _eu_record(hit):
    meta = hit["metadata"]
    if _first(meta, "status") == "31094502" and _first(meta, "type") == "8":
        return _eu_third_party(meta, hit)
    identifier = _first(meta, "identifier")
    title = _first(meta, "title")
    if (
        not isinstance(identifier, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", identifier)
        or not title
    ):
        raise ValueError("Missing EU grant topic identifier or title.")
    if _first(meta, "type") != "1" or _first(meta, "status") != "31094502":
        raise ValueError("Unexpected EU topic type or status.")
    call = funding._base(EU_TOPIC + identifier, EU, title)
    call["id"] = "eu-topic-" + identifier.lower()
    call["funder"] = "European Union"
    call["status"] = "Open"
    call["summary"] = _plain(_first(meta, "descriptionByte"), 1500) or _plain(
        hit.get("summary"), 1500
    )
    call["eligibility"] = _eu_conditions(_first(meta, "topicConditions"))
    call["currency"] = "EUR"
    call["type"] = "Fellowship" if "fellowship" in title.lower() else "Project"
    days = sorted(
        {
            date.fromisoformat(value[:10])
            for value in meta.get("deadlineDate", [])
            if value
        }
    )
    if days:
        # The search index commonly encodes a calendar day as midnight. It does not establish the cutoff hour.
        future = [day for day in days if day >= date.today()]
        call["deadline"] = (future[0] if future else days[-1]).isoformat()
        if not future:
            call["status"] = "Closed"
        call["deadline_note"] = (
            "Portal deadline dates: "
            + ", ".join(map(str, days))
            + ". Confirm stage, cutoff time and timezone on the topic page."
        )
    return call


def _eu(depth, query):
    limit = LIMITS[EU][depth]
    query_filter = {
        "bool": {
            "must": [
                {"terms": {"type": ["1", "8"]}},
                {"terms": {"status": ["31094502"]}},
            ]
        }
    }
    fields = {
        "query": (None, json.dumps(query_filter), "application/json"),
        "languages": (None, '["en"]', "application/json"),
    }
    # Sort on a stable field available in both current and older index records.
    if depth != "quick" or not query:
        fields["sort"] = (None, '{"field":"ccm2Id","order":"DESC"}', "application/json")
    calls, errors = {}, []
    for page in range(1, limit // 20 + 1):
        try:
            result = _post(
                EU_SEARCH,
                params={
                    "apiKey": "SEDIA",
                    "text": query or "*",
                    "pageSize": 20,
                    "pageNumber": page,
                },
                files=fields,
            )
            hits = result["results"]
            if not isinstance(hits, list):
                raise ValueError("Unrecognised EU search results.")
            for hit in hits:
                try:
                    call = _eu_record(hit)
                    calls[call["id"]] = call
                except ERRORS:
                    errors.append(
                        "An EU topic had incomplete or unrecognised metadata."
                    )
            if len(hits) < 20 or page * 20 >= int(result["totalResults"]):
                break
        except ERRORS as exc:
            errors.append(f"Page {page}: {funding._error(exc)}")
            break
    return list(calls.values()), " ".join(dict.fromkeys(errors))


def _us_data(method, payload):
    result = _post(US_API + method, json=payload)
    if result.get("errorcode") != 0 or not isinstance(result.get("data"), dict):
        raise ValueError("Grants.gov API did not confirm success.")
    return result["data"]


def _dollars(value):
    raw = str(value).replace(",", "")
    return int(raw) if raw.isdecimal() else None


def _us_record(hit, with_details=True):
    identifier = str(hit["id"])
    if (
        not identifier.isdecimal()
        or not hit.get("title")
        or hit.get("oppStatus") != "posted"
    ):
        raise ValueError("Missing or unexpected posted opportunity metadata.")
    call = funding._base(US_TOPIC + identifier, US, hit["title"])
    call.update(
        id="grants-gov-" + identifier,
        funder=hit.get("agency") or US,
        currency="USD",
        status="Open",
        type="Project",
        detail_level="listing",
        summary="Grants.gov listing. Read the linked agency synopsis for the project scope and applicant conditions.",
    )
    if hit.get("lastUpdatedDate"):
        call["listing_updated"] = str(hit["lastUpdatedDate"])
    if hit.get("closeDate"):
        day = datetime.strptime(hit["closeDate"], "%m/%d/%Y").date()
        call["deadline"] = day.isoformat()
        call["deadline_note"] = (
            "Grants.gov closing date. Confirm the submission time and agency-specific instructions."
        )
        if day < date.today():
            call["status"] = "Closed"
    if not with_details:
        return call, ""
    try:
        return hydrate_us_listing(call), ""
    except ValueError as exc:
        return call, f"Listing {identifier} verified, details unavailable: {exc}"


def hydrate_us_listing(listing):
    """Fetch a fresh official synopsis for a verified US listing without following its URL."""
    match = re.fullmatch(r"grants-gov-([0-9]{1,12})", str(listing.get("id", "")))
    if (
        listing.get("source") != US
        or not match
        or listing.get("url") != US_TOPIC + match.group(1)
    ):
        raise ValueError("Select a verified Grants.gov listing.")
    identifier = match.group(1)
    try:
        data = _us_data("fetchOpportunity", {"opportunityId": int(identifier)})
        if str(data.get("id")) != identifier or not isinstance(
            data.get("synopsis"), dict
        ):
            raise ValueError("Detail response did not match the listed opportunity.")
        syn = data["synopsis"]
        call = dict(listing)
        call["checked"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        call.update(amount=None, basis="unknown", amount_note="")
        call.pop("amount_min", None)
        if data.get("opportunityTitle"):
            call["title"] = str(data["opportunityTitle"])
        if syn.get("agencyName"):
            call["funder"] = str(syn["agencyName"])
        if data.get("ost"):
            status = str(data["ost"]).casefold()
            call["status"] = {
                "posted": "Open",
                "closed": "Closed",
                "archived": "Closed",
            }.get(status, "Uncertain")
        if syn.get("responseDateStr"):
            day = date.fromisoformat(syn["responseDateStr"][:10])
            call["deadline"] = day.isoformat()
            call["deadline_note"] = (
                "Grants.gov closing date. Confirm the submission time and agency-specific instructions."
            )
            if day < date.today():
                call["status"] = "Closed"
        call["detail_level"] = "synopsis"
        call["details_checked"] = call["checked"]
        call["summary"] = _plain(syn.get("synopsisDesc"), 1500)
        eligible = [
            str(t["description"])
            for t in syn.get("applicantTypes", [])
            if t.get("description")
        ]
        evidence = [
            _plain(syn.get("applicantEligibilityDesc"), 1500),
            ", ".join(eligible),
        ]
        call["eligibility"] = funding._short(" ".join(s for s in evidence if s), 2200)
        ceiling, floor = (_dollars(syn.get(k)) for k in ("awardCeiling", "awardFloor"))
        if ceiling:
            call.update(
                amount=ceiling,
                basis="total",
                amount_note="Published award ceiling per award, in US dollars.",
            )
            if floor is not None and 0 <= floor <= ceiling:
                call["amount_min"] = floor
                call["amount_note"] += f" Published award floor: USD {floor:,}."
        return call
    except ERRORS as exc:
        raise ValueError(
            "Grants.gov synopsis unavailable. Check the original announcement or retry later."
        ) from exc


def merge_listing(current, previous):
    """Retain recently checked synopsis evidence when a broad search returns the same listing."""
    if (
        current.get("source") != US
        or current.get("detail_level") != "listing"
        or not previous
        or previous.get("detail_level") not in {"synopsis", "cached synopsis"}
    ):
        return current
    # The public search API often has no update timestamp. Compare every comparable
    # listing field and age the detail separately, instead of silently refreshing it.
    for field in (
        "id",
        "url",
        "title",
        "funder",
        "status",
        "deadline",
        "listing_updated",
    ):
        if current.get(field) != previous.get(field):
            return current
    detail_date = previous.get("details_checked")
    try:
        age = datetime.fromisoformat(current["checked"]) - datetime.fromisoformat(
            detail_date
        )
    except (KeyError, TypeError, ValueError):
        return current
    if not timedelta(0) <= age <= timedelta(days=7):
        return current
    result = dict(current)
    for field in (
        "summary",
        "eligibility",
        "amount",
        "amount_min",
        "amount_note",
        "basis",
    ):
        if field in previous:
            result[field] = previous[field]
    result.update(detail_level="cached synopsis", details_checked=detail_date)
    return result


def _us(depth, query):
    limit = LIMITS[US][depth]
    calls, errors = {}, []
    page_size = min(100 if depth == "deep" else 20, limit)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for offset in range(0, limit, page_size):
            try:
                params = {
                    "oppStatuses": "posted",
                    "fundingInstruments": "G|CA",
                    "rows": page_size,
                    "startRecordNum": offset,
                    "keyword": query,
                }
                if not query:
                    params["sortBy"] = "openDate|desc"
                data = _us_data("search2", params)
                hits = data["oppHits"]
                if not isinstance(hits, list):
                    raise ValueError("Unrecognised Grants.gov search results.")
                work = [
                    pool.submit(_us_record, hit, offset + i < 40)
                    for i, hit in enumerate(hits)
                ]
                for future in work:
                    try:
                        call, err = future.result()
                        calls[call["id"]] = call
                        if err:
                            errors.append(err)
                    except ERRORS:
                        errors.append(
                            "A posted opportunity had incomplete or unrecognised metadata."
                        )
                if len(hits) < page_size or offset + page_size >= int(data["hitCount"]):
                    break
            except ERRORS as exc:
                errors.append(f"Page {offset // page_size + 1}: {funding._error(exc)}")
                break
    return list(calls.values()), " ".join(dict.fromkeys(errors))[:1200]


def fetch(name, depth, query=""):
    if name not in CATALOG or depth not in LIMITS[name]:
        raise ValueError("Unsupported funding portal or search depth.")
    search = _eu if name == EU else _us
    calls, error = search(depth, query.strip()[:200])
    return name, calls, error
