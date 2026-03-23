import argparse
import hashlib
import json
import re
import time
from collections import deque
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


class SimpleCrawler:
    def __init__(
        self,
        user_agent="MyDatasetCrawler/1.0",
        crawl_delay=1.0,
        output_dir="beautiful/crawled_data",
        allowed_domains=None,
        status_callback=None,
    ):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})

        retry_strategy = Retry(
            total=3,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "HEAD"],
        )

        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

        self.visited_urls = set()
        self.saved_hashes = set()
        self.robot_parsers = {}
        self.user_agent = user_agent
        self.crawl_delay = crawl_delay
        self.allowed_domains = {domain.lower() for domain in (allowed_domains or [])}
        self.strict_allowed_domains = bool(allowed_domains)
        self.output_dir = Path(output_dir)
        self.pages_dir = self.output_dir / "pages"
        self.dataset_path = self.output_dir / "dataset.jsonl"
        self.status_callback = status_callback
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        self.load_existing_hashes()

    def log(self, message):
        if self.status_callback:
            self.status_callback(message)
            return
        print(message)

    def load_existing_hashes(self):
        if not self.dataset_path.exists():
            return

        with self.dataset_path.open("r", encoding="utf-8") as file:
            for line in file:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue

                content = record.get("content")
                if not content:
                    continue

                content_hash = hashlib.md5(content.encode("utf-8")).hexdigest()
                self.saved_hashes.add(content_hash)

    def get_robot_parser(self, url):
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if host in self.robot_parsers:
            return self.robot_parsers[host]

        robots_url = f"{parsed.scheme}://{host}/robots.txt"
        parser = RobotFileParser()
        parser.set_url(robots_url)
        try:
            parser.read()
        except Exception:
            self.robot_parsers[host] = None
            return None

        self.robot_parsers[host] = parser
        return parser

    def can_fetch(self, url):
        parser = self.get_robot_parser(url)
        if parser is None:
            return False
        return parser.can_fetch(self.user_agent, url)

    def normalize_url(self, base_url, href):
        if not href:
            return None

        merged = urljoin(base_url, href)
        merged, _ = urldefrag(merged)
        parsed = urlparse(merged)

        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None

        path = parsed.path or "/"
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")

        normalized = parsed._replace(netloc=parsed.netloc.lower(), path=path, fragment="")
        return normalized.geturl()

    def is_allowed_domain(self, url):
        if not self.allowed_domains:
            return True

        hostname = urlparse(url).netloc.lower()
        return any(
            hostname == domain or hostname.endswith(f".{domain}")
            for domain in self.allowed_domains
        )

    def register_domain(self, url):
        if self.strict_allowed_domains:
            return
        hostname = urlparse(url).netloc.lower()
        if hostname:
            self.allowed_domains.add(hostname)

    def fetch_page(self, url):
        if url in self.visited_urls:
            return None

        if not self.is_allowed_domain(url):
            return None

        if not self.can_fetch(url):
            self.log(f"Skip by robots.txt: {url}")
            return None

        try:
            response = self.session.get(url, timeout=10)
            response.raise_for_status()

            content_type = response.headers.get("Content-Type", "").lower()
            if "text/html" not in content_type:
                self.log(f"Skip non-HTML page: {url}")
                self.visited_urls.add(url)
                return None

            response.encoding = response.apparent_encoding
            self.visited_urls.add(url)
            return response.text
        except requests.RequestException as exc:
            self.log(f"Request failed: {url} -> {exc}")
            return None

    def extract_links(self, soup, base_url):
        links = []
        for tag in soup.find_all("a", href=True):
            normalized = self.normalize_url(base_url, tag["href"])
            if normalized and self.is_allowed_domain(normalized):
                links.append(normalized)
        return list(dict.fromkeys(links))

    def extract_content(self, soup):
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        content_root = soup.find("main") or soup.find("article") or soup.body or soup
        text_blocks = []
        for tag in content_root.find_all(
            ["h1", "h2", "h3", "p", "li", "blockquote"]
        ):
            text = tag.get_text(" ", strip=True)
            if text:
                text_blocks.append(text)

        unique_blocks = list(dict.fromkeys(text_blocks))
        return "\n".join(unique_blocks).strip()

    def parse_page(self, html, url):
        soup = BeautifulSoup(html, "html.parser")
        title = soup.title.get_text(strip=True) if soup.title else "Untitled"
        content = self.extract_content(soup)
        links = self.extract_links(soup, url)

        if not content:
            return None, links

        content_hash = hashlib.md5(content.encode("utf-8")).hexdigest()
        if content_hash in self.saved_hashes:
            return None, links

        self.saved_hashes.add(content_hash)

        return (
            {
                "url": url,
                "title": title,
                "content": content,
                "source_domain": urlparse(url).netloc.lower(),
                "crawled_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            },
            links,
        )

    def build_page_filename(self, url):
        parsed = urlparse(url)
        slug = parsed.path.strip("/") or "index"
        slug = slug.replace("/", "_")
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", slug).strip("._")
        if not slug:
            slug = "page"

        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
        return f"{slug[:80]}_{digest}.txt"

    def save_record(self, data):
        text_filename = self.build_page_filename(data["url"])
        text_path = self.pages_dir / text_filename

        with self.dataset_path.open("a", encoding="utf-8") as file:
            record = dict(data)
            record["text_file"] = str(text_path.resolve())
            file.write(json.dumps(record, ensure_ascii=False) + "\n")

        with text_path.open("w", encoding="utf-8") as file:
            file.write(f"URL: {data['url']}\n")
            file.write(f"Title: {data['title']}\n\n")
            file.write(data["content"])

    def crawl_one(self, url):
        normalized = self.normalize_url(url, url)
        if not normalized:
            raise ValueError("Invalid URL")

        self.register_domain(normalized)

        html = self.fetch_page(normalized)
        if not html:
            return 0

        data, _ = self.parse_page(html, normalized)
        if not data:
            return 0

        self.save_record(data)
        self.log(f"Saved: {normalized}")
        return 1

    def crawl_site(self, start_url, max_pages=20):
        normalized_start = self.normalize_url(start_url, start_url)
        if not normalized_start:
            raise ValueError("Invalid start URL")

        self.register_domain(normalized_start)

        queue = deque([normalized_start])
        queued_urls = {normalized_start}
        fetched_pages = 0
        saved_pages = 0

        while queue and fetched_pages < max_pages:
            current_url = queue.popleft()
            html = self.fetch_page(current_url)
            time.sleep(self.crawl_delay)

            if not html:
                continue

            fetched_pages += 1
            data, links = self.parse_page(html, current_url)

            if data:
                self.save_record(data)
                saved_pages += 1
                self.log(f"Saved [{saved_pages}/{max_pages}]: {current_url}")

            for link in links:
                if link in self.visited_urls or link in queued_urls:
                    continue
                queue.append(link)
                queued_urls.add(link)

        summary = {
            "start_url": normalized_start,
            "fetched_pages": fetched_pages,
            "saved_pages": saved_pages,
            "output_dir": str(self.output_dir.resolve()),
        }

        summary_path = self.output_dir / "last_run_summary.json"
        with summary_path.open("w", encoding="utf-8") as file:
            json.dump(summary, file, ensure_ascii=False, indent=2)

        return summary

    def crawl_many(self, start_urls, max_pages=20):
        summaries = []
        total_fetched = 0
        total_saved = 0

        for start_url in start_urls:
            summary = self.crawl_site(start_url, max_pages=max_pages)
            summaries.append(summary)
            total_fetched += summary["fetched_pages"]
            total_saved += summary["saved_pages"]

        combined = {
            "sites": summaries,
            "site_count": len(summaries),
            "total_fetched_pages": total_fetched,
            "total_saved_pages": total_saved,
            "output_dir": str(self.output_dir.resolve()),
        }

        summary_path = self.output_dir / "last_run_summary.json"
        with summary_path.open("w", encoding="utf-8") as file:
            json.dump(combined, file, ensure_ascii=False, indent=2)

        return combined


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="Crawl a site and save text data for later dataset cleaning."
    )
    parser.add_argument("start_url", help="The first page to crawl.")
    parser.add_argument(
        "--max-pages",
        type=int,
        default=20,
        help="Maximum number of HTML pages to fetch.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.0,
        help="Delay in seconds between requests.",
    )
    parser.add_argument(
        "--output-dir",
        default="beautiful/crawled_data",
        help="Directory used to save dataset files.",
    )
    parser.add_argument(
        "--user-agent",
        default="MyDatasetCrawler/1.0",
        help="User-Agent sent with each request.",
    )
    parser.add_argument(
        "--allowed-domain",
        action="append",
        default=[],
        help="Limit crawling to these domains. Can be used more than once.",
    )
    return parser


def main():
    parser = build_arg_parser()
    args = parser.parse_args()

    crawler = SimpleCrawler(
        user_agent=args.user_agent,
        crawl_delay=args.delay,
        output_dir=args.output_dir,
        allowed_domains=args.allowed_domain,
    )
    summary = crawler.crawl_site(args.start_url, max_pages=args.max_pages)

    print("\nCrawl finished.")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
