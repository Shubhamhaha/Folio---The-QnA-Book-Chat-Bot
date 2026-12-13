"""Compare Folio runs that used the same catalog, questions, and scoring rules."""

import argparse
import json
import math
from pathlib import Path


def _cell(value):
    return str(value).replace("|", r"\|").replace("\r", " ").replace("\n", " ")


def _p95(rows):
    values = sorted(row["elapsed_ms"] for row in rows)
    return f"{values[math.ceil(len(values) * 0.95) - 1]:,.0f}" if values else "—"


def _score(rows):
    return f"{sum(row['passed'] for row in rows)}/{len(rows)}"


def comparison_markdown(reports):
    if len(reports) < 2:
        raise ValueError("Provide at least two experiment reports.")
    fingerprints = {report.get("dataset_fingerprint") for report in reports}
    if len(fingerprints) != 1 or None in fingerprints:
        raise ValueError("Compare only reports with the same fixture and questions.")
    if any(not report.get("profile") or not report["cases"] for report in reports):
        raise ValueError("Each report must include an API-verified model profile and completed cases.")

    rows_by_profile = [{row["id"]: row for row in report["cases"]} for report in reports]
    case_ids = list(rows_by_profile[0])
    if any(set(rows) != set(case_ids) for rows in rows_by_profile):
        raise ValueError("The reports contain different case IDs.")
    model_cases = [identifier for identifier in case_ids if any(
        (rows[identifier].get("model_usage") or {}).get("calls", 0) for rows in rows_by_profile
    )]
    lines = [
        "# Folio model comparison",
        "",
        f"{len(case_ids)} questions on the same fictional catalog. A case passes when it meets every automated check.",
        "",
        "| Experiment | Model | Prompt | All cases | Held out | Model-dependent | p95 overall (ms) | p95 model-dependent (ms) | Input / output tokens | Calls reporting usage |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    detail = []
    for report, mapping in zip(reports, rows_by_profile):
        profile = report["profile"]
        rows = list(mapping.values())
        held_out = [row for row in rows if row.get("split") == "held_out"]
        generated = [mapping[identifier] for identifier in model_cases]
        usage = [row["model_usage"] for row in rows if row.get("model_usage")]
        calls = sum(record["calls"] for record in usage)
        measured = sum(record["calls_with_usage"] for record in usage)
        token_pair = "—"
        if measured:
            token_pair = f'{sum(record["input_tokens"] for record in usage):,} / {sum(record["output_tokens"] for record in usage):,}'
            if measured < calls:
                token_pair += " (partial)"
        lines.append("| " + " | ".join(map(_cell, [
            profile["name"], profile["model"], profile["prompt_variant"], _score(rows), _score(held_out),
            _score(generated), _p95(rows), _p95(generated), token_pair, f"{measured}/{calls}",
        ])) + " |")
        unavailable = [row["id"] for row in rows if not row["checks"].get("response_available")]
        if unavailable:
            detail.append(f"- **{profile['name']} unavailable responses** ({len(unavailable)}) " + ", ".join(unavailable))

    lines += [
        "",
        "- Model-dependent cases invoked an LLM in at least one run. Timing includes retrieval and any provider retries.",
        "- Token totals come from provider usage reports. Each profile used a fresh answer cache.",
        "- Automated checks cover expected facts, sources, scope, and abstention. They do not measure full factual accuracy.",
        *detail,
        "",
        "## Cases with different outcomes",
        "",
    ]
    names = [_cell(report["profile"]["name"]) for report in reports]
    differing = [identifier for identifier in case_ids if len({
        rows[identifier]["passed"] for rows in rows_by_profile
    }) > 1]
    if not differing:
        lines.append("Every profile had the same automated result on each case.")
    else:
        lines.extend(["| Case | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)])
        for identifier in differing:
            lines.append(f"| {_cell(identifier)} | " + " | ".join(
                "Pass" if rows[identifier]["passed"] else _cell(", ".join(
                    check for check, passed in rows[identifier]["checks"].items() if not passed
                ))
                for rows in rows_by_profile
            ) + " |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, default=Path("eval-reports/model-comparison.md"))
    args = parser.parse_args()
    try:
        reports = [json.loads(path.read_text(encoding="utf-8")) for path in args.reports]
        text = comparison_markdown(reports)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"Comparison could not run: {exc}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    print(f"Comparison saved to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
