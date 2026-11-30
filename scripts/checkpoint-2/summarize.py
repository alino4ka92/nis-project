"""Validate and summarize the paired Q01 experiment on A and C."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median


METRICS = ("elapsed_ms", "read_rows", "read_bytes", "cpu_time_us", "memory_usage_bytes")
VARIANTS = {"A": "by_counter_8192", "C": "by_counter_2048"}


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def schedule(repeats, warmups):
    if type(repeats) is not int or repeats < 6 or type(warmups) is not int or warmups < 1:
        raise ValueError("Use at least six measured rounds and one warmup per variant")
    return [
        {"phase": phase, "round": number, "variant": variant}
        for phase, count in (("warmup", warmups), ("measure", repeats))
        for number in range(1, count + 1)
        for variant in ("AC" if number % 2 else "CA")
    ]


def query_id(run_id, item):
    return f"{run_id}-Q01-{item['variant']}-{item['phase']}{item['round']}"


def read_rows(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def summarize(directory):
    run = read_json(directory / "run.json")
    if run["status"] != "complete":
        raise ValueError("Cannot summarize an incomplete or failed run")
    expected = schedule(run["measured_rounds"], run["warmup_rounds"])
    answers = read_rows(directory / "answers.jsonl")
    if len(answers) != len(expected):
        raise ValueError("Missing or extra query answers")
    for actual, item in zip(answers, expected):
        if any(actual.get(key) != value for key, value in item.items()):
            raise ValueError("The actual execution order differs from the paired protocol")
        if actual["query_id"] != query_id(run["run_id"], item):
            raise ValueError("An answer belongs to another run or phase")
        if actual["answer"] != run["expected_answer"]:
            raise ValueError("An answer differs from the independent reference")
    if read_json(directory / "parts-before.json") != read_json(directory / "parts-after.json"):
        raise ValueError("Active parts changed during the experiment")

    logs = read_rows(directory / "query-log.jsonl")
    by_id = {row["query_id"]: row for row in logs}
    if (len(by_id) != len(logs) or set(by_id) != {row["query_id"] for row in answers}
            or any(row["type"] != "QueryFinish" or row["exception_code"] != 0
                   or row["is_initial_query"] != 1 for row in logs)):
        raise ValueError("The query log is incomplete or contains failed/duplicate executions")

    measured = read_rows(directory / "measurements.jsonl")
    expected_ids = {query_id(run["run_id"], item): item for item in expected if item["phase"] == "measure"}
    seen = set()
    indexed = {}
    for row in measured:
        qid = row["query_id"]
        item = expected_ids.get(qid)
        if item is None or qid in seen or any(row.get(key) != value for key, value in item.items()):
            raise ValueError("Unexpected, duplicate, foreign or warmup measurement")
        if type(row["round"]) is not int:
            raise ValueError("Round numbers must be integers")
        keys = (*METRICS, "user_cpu_time_us", "system_cpu_time_us")
        if any(type(row.get(key)) is not int or row[key] < 0 for key in keys):
            raise ValueError("Metrics must be nonnegative integers")
        if not row.get("has_cpu_events"):
            raise ValueError("CPU counters are unavailable")
        if row["cpu_time_us"] != row["user_cpu_time_us"] + row["system_cpu_time_us"]:
            raise ValueError("CPU total differs from its components")
        if any(row[key] != by_id[qid][key] for key in (*keys, "has_cpu_events")):
            raise ValueError("A measurement differs from its source query-log record")
        seen.add(qid)
        indexed[row["round"], row["variant"]] = row
    if seen != set(expected_ids):
        raise ValueError("Some measured repetitions are missing")

    summaries = []
    for variant in VARIANTS:
        result = {"variant": variant, "table": VARIANTS[variant], "repeats": run["measured_rounds"]}
        for key in METRICS:
            values = [row[key] for row in measured if row["variant"] == variant]
            result.update({f"{key}_median": median(values), f"{key}_min": min(values), f"{key}_max": max(values)})
        summaries.append(result)
    paired = [
        {"round": number, "order": "AC" if number % 2 else "CA",
         "A_elapsed_ms": indexed[number, "A"]["elapsed_ms"],
         "C_elapsed_ms": indexed[number, "C"]["elapsed_ms"],
         "A_minus_C_ms": indexed[number, "A"]["elapsed_ms"] - indexed[number, "C"]["elapsed_ms"]}
        for number in range(1, run["measured_rounds"] + 1)
    ]
    a, c = summaries
    differences = [row["A_minus_C_ms"] for row in paired]
    threshold = max(1, *(row["elapsed_ms_max"] - row["elapsed_ms_min"] for row in summaries))
    same_direction = all(d > 0 for d in differences) or all(d < 0 for d in differences)
    comparison = {
        "paired_difference_ms_median": median(differences),
        "paired_difference_ms_min": min(differences), "paired_difference_ms_max": max(differences),
        "timer_resolution_ms": 1, "spread_threshold_ms": threshold,
        "needs_followup": not (same_direction and abs(median(differences)) > threshold),
        "criterion": "All paired differences must have one strict sign and their median magnitude must exceed both observed time ranges and 1 ms; confirm in a separate series before claiming speedup.",
        "time_ratio_A_over_C": a["elapsed_ms_median"] / c["elapsed_ms_median"] if c["elapsed_ms_median"] else None,
        "read_rows_reduction": 1 - c["read_rows_median"] / a["read_rows_median"] if a["read_rows_median"] else None,
        "read_bytes_reduction": 1 - c["read_bytes_median"] / a["read_bytes_median"] if a["read_bytes_median"] else None,
    }
    return summaries, paired, comparison


def write_tsv(path, records):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def write_summary(directory):
    summaries, paired, comparison = summarize(directory)
    write_tsv(directory / "summary.tsv", summaries)
    write_tsv(directory / "paired.tsv", paired)
    write_json(directory / "comparison.json", comparison)
    return summaries, paired, comparison


def print_summary(summaries, paired, comparison):
    print("\nQ01: median [min, max]; warmups excluded")
    print("metric                    A                         C")
    for key in METRICS:
        cells = [f"{r[key + '_median']:g} [{r[key + '_min']}, {r[key + '_max']}]" for r in summaries]
        print(f"{key:25} {cells[0]:25} {cells[1]}")
    print("Paired A-C elapsed_ms:", [row["A_minus_C_ms"] for row in paired])
    print("Read reduction:", comparison["read_rows_reduction"], "(rows),", comparison["read_bytes_reduction"], "(bytes)")
    print("Timing needs followup:", comparison["needs_followup"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    print_summary(*write_summary(args.run_dir))
