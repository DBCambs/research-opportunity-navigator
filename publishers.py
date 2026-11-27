"""Read one public funding directory or RSS/Atom feed as leads. Never follow item links."""

import hashlib
import ipaddress
import re
import socket
import time
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

import certifi
import urllib3
from bs4 import BeautifulSoup
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError

import funding

PREFIX = "Publisher · "
LIMIT = 2_000_000


def public_url(raw):
    if (
        not isinstance(raw, str)
        or not raw.isascii()
        or len(raw) > 1024
        or re.search(r"[\s\\]", raw)
    ):
        raise ValueError("Enter a public HTTPS publisher URL.")
    u = urlsplit(raw)
    host = u.hostname or ""
    if (
        u.scheme != "https"
        or u.username is not None
        or u.password is not None
        or u.port not in (443, None)
        or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", host)
        or host.endswith((".localhost", ".local", ".internal"))
        or any(
            re.search(
                r"token|signature|password|secret|api.?key|credential", name, re.I
            )
            for name, value in parse_qsl(u.query)
        )
        or u.fragment
    ):
        raise ValueError(
            "Use a public HTTPS hostname, without credentials, a fragment or a nonstandard port."
        )
    return urlunsplit(("https", host, u.path or "/", u.query, ""))


def download(url):
    u = urlsplit(public_url(url))
    # Pin the connection to a validated public address; verify TLS against the publisher's hostname.
    addresses = [
        info[4][0]
        for info in socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)
    ]
    if not addresses or any(
        not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast
        for ip in addresses
    ):
        raise ValueError(
            "Publisher does not resolve exclusively to public internet addresses."
        )
    pool = urllib3.HTTPSConnectionPool(
        addresses[0],
        port=443,
        server_hostname=u.hostname,
        assert_hostname=u.hostname,
        cert_reqs="CERT_REQUIRED",
        ca_certs=certifi.where(),
    )
    try:
        with pool.urlopen(
            "GET",
            urlunsplit(("", "", u.path, u.query, "")),
            headers={
                "Host": u.hostname,
                "User-Agent": funding.HEADERS["User-Agent"],
                "Accept-Encoding": "identity",
            },
            timeout=urllib3.Timeout(connect=4, read=7),
            retries=False,
            redirect=False,
            preload_content=False,
        ) as res:
            if res.status != 200:
                raise ValueError(
                    f"Publisher returned HTTP {res.status}. Supply the final public page or feed address."
                )
            data = bytearray()
            start = time.monotonic()
            for chunk in res.stream(65536, decode_content=False):
                data.extend(chunk)
                if len(data) > LIMIT or time.monotonic() - start > 15:
                    raise ValueError("Publisher page exceeded its download limit.")
            return bytes(data)
    finally:
        pool.close()


def lead(url, link, title, summary, kind):
    record = funding._base(link, PREFIX + url, title[:350])
    record.update(
        id="publisher-" + hashlib.sha256((url + "\n" + link).encode()).hexdigest()[:32],
        funder=urlsplit(url).hostname,
        summary=summary[:1500],
        lead=True,
        lead_kind=kind,
        source_note="Publisher discovery lead. Check the linked page for the current round, deadline and applicant terms.",
    )
    return record


def directory(url, data, limit):
    soup = BeautifulSoup(data, "html.parser")
    content = soup.select_one("main, [role=main]") or soup.body
    if content is None:
        raise ValueError("The publisher page has no readable content.")
    for block in content.select("nav,header,footer,script,style,form"):
        block.decompose()
    records = {}
    signal = re.compile(
        r"grant|fellowship|scholarship|studentship|funding opportunit|research award|call for proposals",
        re.I,
    )
    for anchor in content.select("a[href]"):
        title = " ".join(anchor.stripped_strings)
        if not 4 <= len(title) <= 300 or not signal.search(title):
            continue
        if re.search(
            r"how to|privacy|previous|awarded|past awards|subscribe|our grants|grant holders|funding news",
            title,
            re.I,
        ):
            continue
        try:
            link = public_url(urljoin(url, anchor["href"]).split("#", 1)[0])
        except ValueError:
            continue
        if urlsplit(link).hostname != urlsplit(url).hostname or link.rstrip(
            "/"
        ) == url.rstrip("/"):
            continue
        card = anchor.find_parent(["article", "li"])
        paragraph = card.find("p") if card else None
        summary = " ".join(paragraph.stripped_strings) if paragraph else ""
        records.setdefault(link, lead(url, link, title, summary, "Directory lead"))
        if len(records) >= limit:
            break
    if not records:
        raise ValueError(
            "No identifiable funding links on this page. Try the publisher’s scheme directory or RSS feed."
        )
    return list(records.values())


def parse(url, data, limit):
    root = ElementTree.fromstring(data, forbid_dtd=True)
    if root.tag.rsplit("}", 1)[-1].lower() not in {"rss", "feed", "rdf"}:
        raise ValueError("The source is not an RSS or Atom feed.")
    records = {}
    for item in root.iter():
        if item.tag.rsplit("}", 1)[-1] not in ("entry", "item"):
            continue
        title = summary = link = ""
        for child in item:
            tag = child.tag.rsplit("}", 1)[-1]
            value = " ".join("".join(child.itertext()).split())
            if tag == "title":
                title = value
            if tag in ("summary", "description", "content", "encoded") and not summary:
                summary = BeautifulSoup(value[:6000], "html.parser").get_text(
                    " ", strip=True
                )
            if (
                tag == "link"
                and child.get("rel", "alternate") == "alternate"
                and not link
            ):
                link = child.get("href") or value
        if not title or not link:
            continue
        try:
            link = public_url(urljoin(url, link))
        except ValueError:
            continue
        records.setdefault(link, lead(url, link, title, summary, "Feed lead"))
        if len(records) >= limit:
            break
    return list(records.values())


def fetch(name, depth, query=""):
    url = name.removeprefix(PREFIX)
    try:
        data = download(url)
        parse_records = (
            directory
            if re.search(rb"<!doctype\s+html|<html(?:\s|>)", data[:2048], re.I)
            else parse
        )
        records = parse_records(
            url, data, {"quick": 10, "standard": 30, "deep": 100}[depth]
        )
        return name, records, ""
    except (
        ValueError,
        OSError,
        urllib3.exceptions.HTTPError,
        ParseError,
        DefusedXmlException,
    ) as e:
        return (
            name,
            [],
            str(e)
            if isinstance(e, ValueError)
            else f"Publisher unavailable ({type(e).__name__}).",
        )
