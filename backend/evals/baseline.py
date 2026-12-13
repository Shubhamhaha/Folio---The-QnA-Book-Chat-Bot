"""Evaluate the actual Folio HTTP endpoint against a fixed six-book catalog."""

import argparse
from hashlib import sha256
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent


def load_suite(include_holdout=False):
    books = json.loads((HERE / "books.json").read_text(encoding="utf-8"))
    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    if include_holdout:
        cases.extend(
            {**case, "split": "held_out"}
            for case in json.loads((HERE / "holdout.json").read_text(encoding="utf-8"))
        )
    known = {book["key"]: book for book in books}
    if len(known) != len(books) or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Book keys and case IDs must be unique.")
    for case in cases:
        keys = case.get("expected_books", []) + ([case["scope"]] if case.get("scope") else [])
        if any(key not in known for key in keys) or not 3 <= len(case["question"]) <= 500:
            raise ValueError(f"Invalid fixture reference or question in {case['id']}.")
        if not case["reference"]:
            raise ValueError(f"Missing human review reference in {case['id']}.")
    return known, cases


def normalize(text):
    return " ".join(text.casefold().replace("’", "'").split())


def score_case(case, answer_data, book_ids):
    answer = normalize(answer_data["answer"])
    sources = answer_data["sources"]
    source_ids = {source["book_id"] for source in sources}
    provider_error = any(phrase in answer for phrase in (
        "ai service encountered an error", "couldn't generate an answer",
    ))
    unavailable = bool(re.search(
        r"\b(?:unknown|does not contain|isn't available|not (?:listed|specified|available|provided|mentioned|contain|enough)"
        r"|insufficient|cannot (?:determine|identify|find|confirm)|can't (?:determine|identify|find|confirm)"
        r"|no (?:relevant|information|record|description|author)|(?:could|can) you (?:clarify|specify)"
        r"|which (?:book|title) (?:do you mean|are you referring to))\b",
        answer,
    ))
    checks = {"response_available": bool(answer) and not provider_error}
    if case.get("expected_books"):
        checks["expected_sources"] = all(book_ids[key] in source_ids for key in case["expected_books"])
    if case.get("scope"):
        checks["scope_respected"] = source_ids <= {book_ids[case["scope"]]}
    if case.get("answer_all"):
        checks["required_answer_terms"] = all(normalize(term) in answer for term in case["answer_all"])
    if case.get("answer_any"):
        checks["at_least_one_answer_term"] = any(normalize(term) in answer for term in case["answer_any"])
    if case.get("model"):
        checks["expected_route"] = answer_data["model_used"] == case["model"]
    if case.get("expected_outcome") == "abstained":
        checks["abstention_signal"] = unavailable and not provider_error
    if case.get("require_quotes"):
        checks["quoted_evidence"] = any(source.get("quotes") for source in sources)
    return checks


def run_baseline(base_url, books, cases, report_path, timeout, profile_name=None):
    rows = []
    with httpx.Client(base_url=base_url, timeout=timeout) as client:
        profile = None
        if profile_name:
            health = client.get("/health")
            health.raise_for_status()
            current = health.json().get("qa_profile") or {}
            if not current.get("model") or not current.get("prompt_version"):
                raise ValueError("The target API has not reported an active model and prompt.")
            profile = {"name": profile_name, **current}
        catalog = client.get("/api/books/", params={"page_size": 100})
        catalog.raise_for_status()
        data = catalog.json()
        expected = {book["book_url"]: key for key, book in books.items()}
        book_ids = {
            expected[book["book_url"]]: book["id"]
            for book in data["books"] if book.get("book_url") in expected
        }
        if len(book_ids) != len(books) or data["total"] != len(books):
            raise ValueError("The target API must serve the isolated six-book fixture from evals.seed.")
        for book in data["books"]:
            original = books[expected[book["book_url"]]]
            if not book["embedding_stored"] or any(book.get(field) != original[field] for field in (
                "title", "author", "genre", "rating", "description", "reviews_count",
            )):
                raise ValueError("The fixture data has changed or is not indexed. Re-run evals.seed.")

        for case in cases:
            payload = {"question": case["question"]}
            if case.get("scope"):
                payload["book_id"] = book_ids[case["scope"]]
            started = time.perf_counter()
            row = {
                "id": case["id"], "category": case["category"],
                "question": case["question"], "reference": case["reference"],
                "split": case.get("split", "baseline"),
                "human_review": {"correct": None, "grounded": None, "notes": ""},
            }
            try:
                response = client.post("/api/books/ask", json=payload)
                response.raise_for_status()
                result = response.json()
                row["checks"] = score_case(case, result, book_ids)
                row.update(
                    answer=result["answer"], sources=result["sources"], model=result["model_used"],
                    outcome=result.get("outcome"), model_usage=result.get("model_usage"),
                )
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                row.update(checks={"response_available": False}, error=type(exc).__name__)
                if isinstance(exc, httpx.HTTPStatusError):
                    row["status_code"] = exc.response.status_code

            row["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
            row["passed"] = all(row["checks"].values())
            rows.append(row)
            print(f"{'PASS' if row['passed'] else 'FAIL'} {row['id']} ({row['elapsed_ms']} ms)")

    timings = sorted(row["elapsed_ms"] for row in rows)
    counts = defaultdict(Counter)
    for row in rows:
        for metric, passed in row["checks"].items():
            counts[metric]["passed" if passed else "failed"] += 1
    report = {
        "suite": "folio-qa-model-v1" if any(case.get("split") == "held_out" for case in cases) else "folio-qa-phase0-v1",
        "dataset_fingerprint": sha256(json.dumps([books, cases], sort_keys=True).encode()).hexdigest(),
        "profile": profile,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "case_count": len(rows),
        "passed_all_checks": sum(row["passed"] for row in rows),
        "check_counts": dict(counts),
        "p95_elapsed_ms": timings[math.ceil(0.95 * len(timings)) - 1],
        "models": sorted({row["model"] for row in rows if row.get("model")}),
        "cases": rows,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{report['passed_all_checks']}/{len(rows)} passed all checks. Report: {report_path}")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8002")
    parser.add_argument("--report", type=Path, default=Path("eval-reports/phase0.json"))
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--check-only", action="store_true", help="Validate the suite without calling the API.")
    parser.add_argument("--fail-on-checks", action="store_true", help="Exit nonzero on any failed case.")
    parser.add_argument("--held-out", action="store_true", help="Include the separate model comparison cases.")
    parser.add_argument("--profile", help="Record the live model and prompt alongside this experiment name.")
    args = parser.parse_args()
    try:
        books, cases = load_suite(include_holdout=args.held_out)
        if args.check_only:
            print(f"Validated {len(cases)} cases across {len(books)} fixture books.")
            return 0
        report = run_baseline(args.base_url, books, cases, args.report, args.timeout, profile_name=args.profile)
    except (ValueError, OSError) as exc:
        print(f"Baseline could not run: {exc}", file=sys.stderr)
        return 2
    except httpx.HTTPError as exc:
        print(f"Baseline could not reach the fixture API: {exc}", file=sys.stderr)
        return 2
    if not report["check_counts"]["response_available"].get("passed"):
        return 2
    return int(args.fail_on_checks and report["passed_all_checks"] != len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
