import argparse
import json
import threading
import time
from pathlib import Path

try:
    from .beautiful import SimpleCrawler
    from .discover_urls import discover_related_urls
except ImportError:
    from beautiful import SimpleCrawler
    from discover_urls import discover_related_urls

GLOBAL_CRAWL_LOCK = threading.Lock()


class CrawlBatchRunner:
    def __init__(
        self,
        output_dir="beautiful/crawled_data",
        user_agent="MyDatasetCrawler/1.0",
        crawl_delay=1.0,
    ):
        self.output_dir = output_dir
        self.user_agent = user_agent
        self.crawl_delay = crawl_delay

    def normalize_seed_urls(self, seed_urls):
        cleaned = []
        for item in seed_urls:
            value = item.strip()
            if value and not value.startswith("#"):
                cleaned.append(value)
        return list(dict.fromkeys(cleaned))

    def expand_seed_urls(self, seed_urls, auto_discover=False, discover_limit=10, logger=None):
        normalized = self.normalize_seed_urls(seed_urls)
        if not auto_discover:
            return normalized

        expanded = []
        for seed_url in normalized:
            if logger:
                logger(f"Discovering candidate URLs from {seed_url}")
            try:
                discovered = discover_related_urls(
                    seed_url,
                    max_urls=discover_limit,
                    user_agent=self.user_agent,
                    logger=logger,
                )
            except Exception as exc:
                if logger:
                    logger(f"Discovery failed for {seed_url}: {exc}")
                discovered = [seed_url]
            expanded.extend(discovered)

        return list(dict.fromkeys(expanded))

    def run_once(
        self,
        seed_urls,
        max_pages=20,
        auto_discover=False,
        discover_limit=10,
        output_dir=None,
        logger=None,
        stop_event=None,
    ):
        target_output_dir = output_dir or self.output_dir
        seeds = self.normalize_seed_urls(seed_urls)
        if not seeds:
            raise ValueError("At least one URL is required.")

        target_urls = self.expand_seed_urls(
            seeds,
            auto_discover=auto_discover,
            discover_limit=discover_limit,
            logger=logger,
        )

        run_started_at = time.strftime("%Y-%m-%d %H:%M:%S")
        batch_summary = {
            "run_started_at": run_started_at,
            "seed_urls": seeds,
            "target_urls": target_urls,
            "site_summaries": [],
            "fetched_pages": 0,
            "saved_pages": 0,
            "output_dir": str(Path(target_output_dir).resolve()),
            "stopped": False,
        }

        with GLOBAL_CRAWL_LOCK:
            crawler = SimpleCrawler(
                user_agent=self.user_agent,
                crawl_delay=self.crawl_delay,
                output_dir=target_output_dir,
                status_callback=logger,
            )
            for index, target_url in enumerate(target_urls, start=1):
                if stop_event and stop_event.is_set():
                    batch_summary["stopped"] = True
                    break

                if logger:
                    logger(f"[{index}/{len(target_urls)}] Crawling {target_url}")

                site_summary = crawler.crawl_site(target_url, max_pages=max_pages)
                batch_summary["site_summaries"].append(site_summary)
                batch_summary["fetched_pages"] += site_summary["fetched_pages"]
                batch_summary["saved_pages"] += site_summary["saved_pages"]

        batch_summary["run_finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")

        output_path = Path(target_output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        summary_path = output_path / "batch_summary.json"
        with summary_path.open("w", encoding="utf-8") as file:
            json.dump(batch_summary, file, ensure_ascii=False, indent=2)

        if logger:
            logger(
                f"Run finished. Saved {batch_summary['saved_pages']} pages to {batch_summary['output_dir']}"
            )

        return batch_summary


def load_urls_from_file(path):
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"URL file not found: {path}")

    with file_path.open("r", encoding="utf-8") as file:
        return [line.strip() for line in file if line.strip()]


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="Run the crawler on one or more seed URLs."
    )
    parser.add_argument(
        "urls",
        nargs="*",
        help="One or more seed URLs. You can also provide --urls-file.",
    )
    parser.add_argument(
        "--urls-file",
        help="Text file containing one URL per line.",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=20,
        help="Maximum number of pages to fetch for each target URL.",
    )
    parser.add_argument(
        "--auto-discover",
        action="store_true",
        help="Use sitemap.xml and homepage links to discover more seed URLs.",
    )
    parser.add_argument(
        "--discover-limit",
        type=int,
        default=10,
        help="Maximum number of discovered candidate URLs per seed URL.",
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
        help="Directory used to store dataset files.",
    )
    parser.add_argument(
        "--user-agent",
        default="MyDatasetCrawler/1.0",
        help="User-Agent sent with each request.",
    )
    return parser


def main():
    parser = build_arg_parser()
    args = parser.parse_args()

    seed_urls = list(args.urls)
    if args.urls_file:
        seed_urls.extend(load_urls_from_file(args.urls_file))

    runner = CrawlBatchRunner(
        output_dir=args.output_dir,
        user_agent=args.user_agent,
        crawl_delay=args.delay,
    )
    summary = runner.run_once(
        seed_urls=seed_urls,
        max_pages=args.max_pages,
        auto_discover=args.auto_discover,
        discover_limit=args.discover_limit,
        logger=print,
    )

    print("\nBatch finished.")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
