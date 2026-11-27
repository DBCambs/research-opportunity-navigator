"""Source selection, bounded retrieval and explicit portal search keywords."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import uk_host
import charities
import publishers
import funding
import international
import portals

CATALOG = (
    funding.CATALOG
    | charities.CATALOG
    | international.CATALOG
    | portals.CATALOG
    | publishers.CHARITY_CATALOG
)
DEPTHS = ("quick", "standard", "deep")


def validate(settings):
    sources = settings.get("search_sources", list(CATALOG))
    if not isinstance(sources, list) or any(
        not isinstance(x, str) or x not in CATALOG for x in sources
    ):
        raise ValueError("Choose funding sources from the catalogue.")
    uk_role = settings.get("uk_host_role", "")
    if uk_role not in ("", *uk_host.OPTIONS):
        raise ValueError("Select a UK host role from the list.")
    depth = settings.get("search_depth", "standard")
    if depth not in DEPTHS:
        raise ValueError("Choose quick, standard or deep search.")
    query = settings.get("portal_query", "")
    if not isinstance(query, str) or len(query) > 160:
        raise ValueError("Limit the public portal keyword to 160 characters.")
    feed_text = settings.get("search_feeds", "")
    if not isinstance(feed_text, str) or len(feed_text) > 8192:
        raise ValueError("Enter up to eight public funding directory or RSS/Atom URLs.")
    urls = list(
        dict.fromkeys(
            publishers.public_url(line.strip())
            for line in feed_text.splitlines()
            if line.strip()
        )
    )
    include_feeds = settings.get("include_feeds", True)
    if type(include_feeds) is not bool:
        raise ValueError("Choose whether publisher feeds are included.")
    if len(urls) > 8 or (not sources and not (urls and include_feeds)):
        raise ValueError(
            "Select at least one funding source or feed, with a maximum of eight publishers."
        )
    return dict(
        uk_host_role=uk_role,
        search_sources=list(dict.fromkeys(sources)),
        search_depth=depth,
        include_feeds=include_feeds,
        portal_query=query.strip(),
        search_feeds="\n".join(urls),
    )


def scopes(profile):
    names = profile["search_sources"] + [
        publishers.PREFIX + url
        for url in profile["search_feeds"].splitlines()
        if url and profile["include_feeds"]
    ]
    return [
        (
            name,
            profile["search_depth"],
            profile["portal_query"] if name in portals.CATALOG else "",
        )
        for name in names
    ]


def fetch_one(scope):
    name, depth, query = scope
    if name in funding.CATALOG:
        return funding.fetch_group(name, depth, query)
    if name in charities.CATALOG:
        return charities.fetch(name, depth, query)
    if name in international.CATALOG:
        return international.fetch(name, depth, query)
    if name in portals.CATALOG:
        return portals.fetch(name, depth, query)
    return publishers.fetch(name, depth)


def retrieve(scopes_to_fetch):
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(fetch_one, scope): scope for scope in scopes_to_fetch}
        for future in as_completed(futures):
            scope = futures[future]
            try:
                _, calls, error = future.result()
            except Exception as e:
                calls, error = [], f"Retrieval failed ({type(e).__name__})."
            yield scope, calls, error
