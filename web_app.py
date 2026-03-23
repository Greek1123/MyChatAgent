import threading
import time
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from flask import Flask, jsonify, render_template, request

try:
    from .discover_urls import discover_related_urls
    from .read_dataset import load_records, summarize_dataset
    from .run_crawler import CrawlBatchRunner
except ImportError:
    from discover_urls import discover_related_urls
    from read_dataset import load_records, summarize_dataset
    from run_crawler import CrawlBatchRunner

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT_DIR = str((BASE_DIR / "crawled_data").resolve())

app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "templates"),
    static_folder=str(BASE_DIR / "static"),
)


def now_text():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def parse_seed_urls(value):
    if isinstance(value, list):
        raw_urls = value
    else:
        raw_urls = str(value or "").splitlines()

    cleaned = []
    for item in raw_urls:
        candidate = str(item).strip()
        if candidate:
            cleaned.append(candidate)
    return list(dict.fromkeys(cleaned))


def to_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def to_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def to_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class CrawlJobManager:
    def __init__(self):
        self.jobs = {}
        self.lock = threading.Lock()

    def _append_log(self, job_id, message):
        with self.lock:
            job = self.jobs[job_id]
            job["logs"].append({"time": now_text(), "message": message})
            job["logs"] = job["logs"][-120:]
            job["updated_at"] = now_text()

    def _update_job(self, job_id, **changes):
        with self.lock:
            job = self.jobs[job_id]
            job.update(changes)
            job["updated_at"] = now_text()

    def _public_job(self, job):
        return {
            "id": job["id"],
            "status": job["status"],
            "created_at": job["created_at"],
            "updated_at": job["updated_at"],
            "config": deepcopy(job["config"]),
            "logs": deepcopy(job["logs"]),
            "runs": deepcopy(job["runs"]),
            "last_summary": deepcopy(job["last_summary"]),
            "error": job["error"],
            "next_run_at": job["next_run_at"],
        }

    def start_job(self, config):
        job_id = uuid4().hex[:10]
        job = {
            "id": job_id,
            "status": "queued",
            "created_at": now_text(),
            "updated_at": now_text(),
            "config": config,
            "logs": [],
            "runs": [],
            "last_summary": None,
            "error": None,
            "next_run_at": None,
            "thread": None,
            "stop_event": threading.Event(),
        }

        thread = threading.Thread(target=self._run_job, args=(job_id,), daemon=True)
        job["thread"] = thread

        with self.lock:
            self.jobs[job_id] = job

        thread.start()
        return self.get_job(job_id)

    def _run_job(self, job_id):
        with self.lock:
            job = self.jobs[job_id]
            config = deepcopy(job["config"])
            stop_event = job["stop_event"]

        runner = CrawlBatchRunner(
            output_dir=config["output_dir"],
            user_agent=config["user_agent"],
            crawl_delay=config["delay"],
        )

        refresh_minutes = config["refresh_minutes"]
        run_index = 0

        try:
            self._update_job(job_id, status="running")

            while not stop_event.is_set():
                run_index += 1
                self._append_log(job_id, f"Starting crawl run #{run_index}")

                summary = runner.run_once(
                    seed_urls=config["seed_urls"],
                    max_pages=config["max_pages"],
                    auto_discover=config["auto_discover"],
                    discover_limit=config["discover_limit"],
                    output_dir=config["output_dir"],
                    logger=lambda message: self._append_log(job_id, message),
                    stop_event=stop_event,
                )

                run_snapshot = {
                    "run_index": run_index,
                    "started_at": summary["run_started_at"],
                    "finished_at": summary["run_finished_at"],
                    "saved_pages": summary["saved_pages"],
                    "fetched_pages": summary["fetched_pages"],
                    "target_count": len(summary["target_urls"]),
                    "stopped": summary["stopped"],
                }

                with self.lock:
                    job = self.jobs[job_id]
                    job["runs"].append(run_snapshot)
                    job["last_summary"] = summary
                    job["next_run_at"] = None
                    job["updated_at"] = now_text()

                if stop_event.is_set() or summary["stopped"]:
                    break

                if refresh_minutes <= 0:
                    self._update_job(job_id, status="completed")
                    return

                next_run_timestamp = time.time() + (refresh_minutes * 60)
                next_run_at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(next_run_timestamp))
                self._update_job(job_id, status="scheduled", next_run_at=next_run_at)
                self._append_log(job_id, f"Next automatic crawl is scheduled at {next_run_at}")

                if stop_event.wait(refresh_minutes * 60):
                    break

                self._update_job(job_id, status="running", next_run_at=None)

            self._update_job(job_id, status="stopped", next_run_at=None)
            self._append_log(job_id, "Job stopped.")
        except Exception as exc:
            self._update_job(job_id, status="failed", error=str(exc), next_run_at=None)
            self._append_log(job_id, f"Job failed: {exc}")

    def get_job(self, job_id):
        with self.lock:
            job = self.jobs.get(job_id)
            if not job:
                return None
            return self._public_job(job)

    def stop_job(self, job_id):
        with self.lock:
            job = self.jobs.get(job_id)
            if not job:
                return None
            job["stop_event"].set()
        return self.get_job(job_id)


job_manager = CrawlJobManager()


@app.route("/")
def index():
    return render_template(
        "index.html",
        default_output_dir=DEFAULT_OUTPUT_DIR,
    )


@app.post("/api/crawl")
def api_crawl():
    payload = request.get_json(silent=True) or {}
    seed_urls = parse_seed_urls(payload.get("seed_urls"))
    if not seed_urls:
        return jsonify({"error": "At least one URL is required."}), 400

    config = {
        "seed_urls": seed_urls,
        "max_pages": max(to_int(payload.get("max_pages", 20), 20), 1),
        "discover_limit": max(to_int(payload.get("discover_limit", 10), 10), 1),
        "delay": max(to_float(payload.get("delay", 1.0), 1.0), 0.0),
        "output_dir": str(payload.get("output_dir") or DEFAULT_OUTPUT_DIR),
        "user_agent": str(payload.get("user_agent") or "MyDatasetCrawler/1.0"),
        "auto_discover": to_bool(payload.get("auto_discover"), default=True),
        "refresh_minutes": max(to_float(payload.get("refresh_minutes", 0), 0.0), 0.0),
    }
    job = job_manager.start_job(config)
    return jsonify(job), 201


@app.get("/api/jobs/<job_id>")
def api_job(job_id):
    job = job_manager.get_job(job_id)
    if not job:
        return jsonify({"error": "Job not found."}), 404
    return jsonify(job)


@app.post("/api/jobs/<job_id>/stop")
def api_stop_job(job_id):
    job = job_manager.stop_job(job_id)
    if not job:
        return jsonify({"error": "Job not found."}), 404
    return jsonify(job)


@app.post("/api/discover")
def api_discover():
    payload = request.get_json(silent=True) or {}
    seed_urls = parse_seed_urls(payload.get("seed_urls"))
    if not seed_urls:
        return jsonify({"error": "At least one URL is required."}), 400

    max_urls = max(to_int(payload.get("discover_limit", 10), 10), 1)
    user_agent = str(payload.get("user_agent") or "MyDatasetCrawler/1.0")

    discovered_groups = []
    for seed_url in seed_urls:
        try:
            urls = discover_related_urls(
                seed_url,
                max_urls=max_urls,
                user_agent=user_agent,
            )
        except Exception as exc:
            return jsonify({"error": f"Failed to discover URLs for {seed_url}: {exc}"}), 400
        discovered_groups.append({"seed_url": seed_url, "urls": urls})

    return jsonify({"groups": discovered_groups})


@app.get("/api/records")
def api_records():
    output_dir = request.args.get("output_dir") or DEFAULT_OUTPUT_DIR
    dataset_path = Path(output_dir) / "dataset.jsonl"
    limit = max(to_int(request.args.get("limit", 20), 20), 1)
    keyword = request.args.get("keyword") or None

    summary = summarize_dataset(dataset_path)
    records = load_records(dataset_path, limit=limit, keyword=keyword)
    return jsonify({"summary": summary, "records": records})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
