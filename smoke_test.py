import json
import socket
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

try:
    from .read_dataset import load_records
    from .run_crawler import CrawlBatchRunner
except ImportError:
    from read_dataset import load_records
    from run_crawler import CrawlBatchRunner


def get_free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run_smoke_test():
    base_dir = Path(__file__).resolve().parent
    site_dir = base_dir / "test_site"
    output_dir = base_dir / "smoke_test_output" / uuid4().hex[:8]
    output_dir.mkdir(parents=True, exist_ok=True)

    port = get_free_port()
    handler = partial(SimpleHTTPRequestHandler, directory=str(site_dir))
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    try:
        start_url = f"http://127.0.0.1:{port}/"
        runner = CrawlBatchRunner(
            output_dir=str(output_dir),
            crawl_delay=0.1,
        )
        summary = runner.run_once(
            seed_urls=[start_url],
            max_pages=4,
            auto_discover=True,
            discover_limit=4,
            output_dir=str(output_dir),
            logger=print,
        )
        dataset_path = output_dir / "dataset.jsonl"
        records = load_records(dataset_path, limit=10)

        result = {
            "start_url": start_url,
            "dataset_path": str(dataset_path.resolve()),
            "saved_pages": summary["saved_pages"],
            "fetched_pages": summary["fetched_pages"],
            "records_found": len(records),
            "titles": [record.get("title", "") for record in records],
        }
        print("\nSmoke test result")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    run_smoke_test()
