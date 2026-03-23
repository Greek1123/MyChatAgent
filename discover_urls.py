import xml.etree.ElementTree as ET
from urllib.parse import urldefrag, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


def build_session(user_agent):
    session = requests.Session()
    session.headers.update({"User-Agent": user_agent})

    retry_strategy = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "HEAD"],
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def log_message(logger, message):
    if logger:
        logger(message)


def unique_preserve_order(items):
    return list(dict.fromkeys(items))


def normalize_url(base_url, value):
    if not value:
        return None

    merged = urljoin(base_url, value.strip())
    merged, _ = urldefrag(merged)
    parsed = urlparse(merged)

    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None

    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    return parsed._replace(netloc=parsed.netloc.lower(), path=path, fragment="").geturl()


def fetch_text(session, url, logger=None):
    try:
        response = session.get(url, timeout=10)
        response.raise_for_status()
        response.encoding = response.apparent_encoding
        return response.text
    except requests.RequestException as exc:
        log_message(logger, f"Failed to fetch discovery URL: {url} -> {exc}")
        return None


def is_same_domain(url, hostname):
    target = urlparse(url).netloc.lower()
    hostname = hostname.lower()
    return target == hostname or target.endswith(f".{hostname}")


def find_sitemap_locations(start_url, session, logger=None):
    parsed = urlparse(start_url)
    root_url = f"{parsed.scheme}://{parsed.netloc}"
    robots_url = f"{root_url}/robots.txt"
    sitemap_urls = []

    robots_text = fetch_text(session, robots_url, logger=logger)
    if robots_text:
        for line in robots_text.splitlines():
            if line.lower().startswith("sitemap:"):
                sitemap_url = normalize_url(root_url, line.split(":", 1)[1].strip())
                if sitemap_url:
                    sitemap_urls.append(sitemap_url)

    default_sitemap = f"{root_url}/sitemap.xml"
    sitemap_urls.append(default_sitemap)
    return unique_preserve_order(sitemap_urls)


def parse_sitemap(session, sitemap_url, hostname, limit, visited_sitemaps=None, logger=None):
    if limit <= 0:
        return []

    if visited_sitemaps is None:
        visited_sitemaps = set()

    if sitemap_url in visited_sitemaps:
        return []

    visited_sitemaps.add(sitemap_url)
    sitemap_text = fetch_text(session, sitemap_url, logger=logger)
    if not sitemap_text:
        return []

    try:
        root = ET.fromstring(sitemap_text)
    except ET.ParseError:
        log_message(logger, f"Skip invalid sitemap XML: {sitemap_url}")
        return []

    root_name = root.tag.rsplit("}", 1)[-1].lower()
    discovered_urls = []

    if root_name == "urlset":
        for location in root.findall(".//{*}loc"):
            if not location.text:
                continue
            candidate = normalize_url(sitemap_url, location.text)
            if candidate and is_same_domain(candidate, hostname):
                discovered_urls.append(candidate)
            if len(discovered_urls) >= limit:
                break
        return unique_preserve_order(discovered_urls)[:limit]

    if root_name == "sitemapindex":
        for location in root.findall(".//{*}loc"):
            if not location.text:
                continue
            nested_sitemap = normalize_url(sitemap_url, location.text)
            if not nested_sitemap:
                continue
            nested_urls = parse_sitemap(
                session,
                nested_sitemap,
                hostname,
                limit - len(discovered_urls),
                visited_sitemaps=visited_sitemaps,
                logger=logger,
            )
            discovered_urls.extend(nested_urls)
            if len(discovered_urls) >= limit:
                break
        return unique_preserve_order(discovered_urls)[:limit]

    return []


def discover_homepage_links(start_url, session, limit, logger=None):
    parsed = urlparse(start_url)
    root_url = f"{parsed.scheme}://{parsed.netloc}/"
    html = fetch_text(session, root_url, logger=logger)
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    links = []
    for tag in soup.find_all("a", href=True):
        candidate = normalize_url(root_url, tag["href"])
        if candidate and is_same_domain(candidate, parsed.netloc):
            links.append(candidate)
        if len(links) >= limit:
            break
    return unique_preserve_order(links)[:limit]


def discover_related_urls(start_url, max_urls=20, user_agent="MyDatasetCrawler/1.0", logger=None):
    normalized_start = normalize_url(start_url, start_url)
    if not normalized_start:
        raise ValueError("Invalid start URL")

    parsed = urlparse(normalized_start)
    session = build_session(user_agent)
    discovered = [normalized_start]

    for sitemap_url in find_sitemap_locations(normalized_start, session, logger=logger):
        if len(discovered) >= max_urls:
            break
        sitemap_results = parse_sitemap(
            session,
            sitemap_url,
            parsed.netloc,
            max_urls - len(discovered),
            logger=logger,
        )
        discovered.extend(sitemap_results)

    if len(discovered) < max_urls:
        homepage_links = discover_homepage_links(
            normalized_start,
            session,
            max_urls - len(discovered),
            logger=logger,
        )
        discovered.extend(homepage_links)

    final_urls = unique_preserve_order(discovered)[:max_urls]
    log_message(logger, f"Discovered {len(final_urls)} candidate URLs from {normalized_start}")
    return final_urls
