import argparse
import json
from collections import Counter, deque
from pathlib import Path


def iter_records(dataset_path):
    path = Path(dataset_path)
    if not path.exists():
        return

    with path.open("r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            line = line.strip()
            if not line:
                continue

            try:
                yield line_number, json.loads(line)
            except json.JSONDecodeError:
                continue


def record_matches(record, keyword=None):
    if not keyword:
        return True

    haystack = " ".join(
        [
            record.get("title", ""),
            record.get("url", ""),
            record.get("content", ""),
        ]
    ).lower()
    return keyword.lower() in haystack


def load_records(dataset_path="beautiful/crawled_data/dataset.jsonl", limit=20, keyword=None):
    buffer = deque(maxlen=limit if limit and limit > 0 else None)
    for _, record in iter_records(dataset_path) or []:
        if record_matches(record, keyword=keyword):
            buffer.append(record)
    return list(buffer)[::-1]


def summarize_dataset(dataset_path="beautiful/crawled_data/dataset.jsonl"):
    total_records = 0
    domains = Counter()
    newest_titles = deque(maxlen=5)

    for _, record in iter_records(dataset_path) or []:
        total_records += 1
        domain = record.get("source_domain") or "unknown"
        domains[domain] += 1
        newest_titles.append(
            {
                "title": record.get("title", ""),
                "url": record.get("url", ""),
                "crawled_at": record.get("crawled_at", ""),
            }
        )

    return {
        "dataset_path": str(Path(dataset_path).resolve()),
        "total_records": total_records,
        "domain_count": len(domains),
        "top_domains": domains.most_common(5),
        "latest_titles": list(newest_titles)[::-1],
    }


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="Read records from the crawler dataset.jsonl file."
    )
    parser.add_argument(
        "--dataset",
        default="beautiful/crawled_data/dataset.jsonl",
        help="Path to dataset.jsonl.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Number of matching records to print.",
    )
    parser.add_argument(
        "--keyword",
        help="Only show records containing this keyword.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the result as JSON.",
    )
    return parser


def main():
    parser = build_arg_parser()
    args = parser.parse_args()

    summary = summarize_dataset(args.dataset)
    records = load_records(args.dataset, limit=args.limit, keyword=args.keyword)

    if args.json:
        print(
            json.dumps(
                {"summary": summary, "records": records},
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    print("Dataset summary")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("\nRecent records")

    for index, record in enumerate(records, start=1):
        preview = record.get("content", "").replace("\n", " ")
        preview = preview[:180].strip()
        print(f"\n[{index}] {record.get('title', 'Untitled')}")
        print(record.get("url", ""))
        print(preview)


if __name__ == "__main__":
    main()
