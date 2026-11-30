"""Run paired Q01 rounds on A/C, preserving answers, plans and five server metrics."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
from uuid import uuid4

from prepare_tables import FINGERPRINT
from summarize import METRICS, VARIANTS, print_summary, query_id, read_json, schedule, write_json, write_summary


ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "sql/data-skipping"


def validate_definitions(definitions):
    normalized = []
    for variant, expected in (("A", 8192), ("C", 2048)):
        ddl = definitions[variant]
        settings = re.search(r"\bSETTINGS\s+(.*)\Z", ddl, flags=re.DOTALL)
        granularity = re.search(
            r"(?:^|,)\s*index_granularity\s*=\s*([0-9]+)\s*(?=,|;?\s*$)",
            settings.group(1),
        ) if settings else None
        actual = int(granularity.group(1)) if granularity else None
        if actual != expected:
            raise ValueError(
                f"Variant {variant} (nis_skipping.{VARIANTS[variant]}): "
                f"expected index_granularity={expected}, got {actual if actual is not None else 'missing'}"
            )
        start = settings.start(1) + granularity.start(1)
        end = settings.start(1) + granularity.end(1)
        normalized.append((ddl[:start] + "GRANULARITY" + ddl[end:])
                          .replace("nis_skipping." + VARIANTS[variant], "VARIANT"))
    if normalized[0] != normalized[1] or "index_granularity_bytes = 0" not in normalized[0]:
        raise ValueError("A/C differ in more than the intended row granularity")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context")
    parser.add_argument("--container", default="nis-clickhouse")
    parser.add_argument("--data-dir", type=Path, default=ROOT / ".local/data/checkpoint-1-all")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--repeats", type=int, default=6)
    parser.add_argument("--warmups", type=int, default=1)
    args = parser.parse_args()
    entries = schedule(args.repeats, args.warmups)
    run_id = "nis-kt2-" + uuid4().hex
    output = args.output_dir or ROOT / ".local/results/checkpoint-2-metrics" / run_id
    output.mkdir(parents=True, exist_ok=False)
    docker = ["docker"] + (["--context", args.context] if args.context else [])
    settings_text = (SQL / "settings.sql").read_text()
    settings = {name: int(value) for name, value in re.findall(r"SET\s+(\w+)\s*=\s*(\d+)\s*;", settings_text)}
    if len(settings) != 11:
        raise ValueError("Unexpected settings.sql: review the collector's settings parser")
    client = docker + ["exec", "-i", args.container, "clickhouse-client",
                       "--output_format_json_quote_64bit_integers=0"]
    for name, value in settings.items():
        client.append(f"--{name}={value}")

    def query(sql, raw=False, qid=None, **params):
        command = client + ["--format", "TSVRaw" if raw else "JSONEachRow", "--query", sql]
        if qid:
            command.extend(["--query_id", qid])
        for name, value in params.items():
            command.extend(["--param_" + name, str(value)])
        process = subprocess.run(command, capture_output=True, text=True)
        if process.returncode:
            raise RuntimeError(process.stderr.strip())
        return process.stdout if raw else [json.loads(line) for line in process.stdout.splitlines()]

    def parts():
        return query("SELECT table, name, part_type, rows, marks, marks_bytes, primary_key_size, "
                     "data_compressed_bytes, data_uncompressed_bytes, bytes_on_disk "
                     "FROM system.parts WHERE active AND database='nis_skipping' "
                     "AND table IN ('by_counter_8192','by_counter_2048') ORDER BY table, name")

    def no_background_work():
        for table, condition in (("merges", ""), ("mutations", "AND NOT is_done")):
            [row] = query(f"SELECT count() AS n FROM system.{table} WHERE database='nis_skipping' "
                          f"AND table IN ('by_counter_8192','by_counter_2048') {condition}")
            if row["n"]:
                raise ValueError(f"Active {table} on measured tables")

    run = {
        "run_id": run_id, "status": "running", "query": "Q01", "variants": VARIANTS,
        "warmup_rounds": args.warmups, "measured_rounds": args.repeats, "settings": settings,
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "command": ["python3", "scripts/checkpoint-2/measure.py", *sys.argv[1:]],
        "host_platform": platform.platform(),
    }
    write_json(output / "run.json", run)
    try:
        manifest = read_json(ROOT / "artifacts/checkpoint-1/clickbench-sample.json")
        reference = read_json(ROOT / "artifacts/checkpoint-2/workload/reference.json")
        probe = (SQL / "queries/Q01-counter_eq.sql").read_text()
        digest = reference["answers"]["Q01"]["sql_sha256"]
        if hashlib.sha256(probe.encode()).hexdigest() != digest:
            raise ValueError("Q01 differs from the SQL used to calculate its independent reference")
        with (args.data_dir / manifest["sample_file"]).open("rb") as stream:
            sample_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        container_file = "/var/lib/clickhouse/user_files/nis-checkpoint-1/hits_small.parquet"
        container_digest = subprocess.check_output(docker + ["exec", args.container, "sha256sum", container_file], text=True).split()[0]
        if not sample_digest == container_digest == manifest["sample_sha256"] == reference["sample_sha256"]:
            raise ValueError("Input Parquet hashes do not match the frozen sample")
        run.update({"sample_sha256": sample_digest, "query_sha256": digest,
                    "input_rows": manifest["rows"], "expected_answer": {
                        key: reference["answers"]["Q01"][key] for key in ("matched_rows", "width_sum")}})
        [build] = query("SELECT version() AS version, "
                        "(SELECT value FROM system.build_options WHERE name='VERSION_GITHASH') AS git_hash")
        if build != {"version": "26.9.27.3", "git_hash": "4bea8b37b2588dd169ac54ac746bb82f09fd2c7b"}:
            raise ValueError(f"Unexpected ClickHouse build: {build}")
        run["build"] = build
        info = json.loads(subprocess.check_output(docker + ["info", "--format", "{{json .}}"], text=True))
        run["docker_resources"] = {k: info[k] for k in ("Architecture", "NCPU", "MemTotal", "KernelVersion")}
        [container] = json.loads(subprocess.check_output(docker + ["inspect", args.container], text=True))
        run["container_limits"] = {k: container["HostConfig"][k] for k in ("NanoCpus", "CpuQuota", "CpuPeriod", "CpusetCpus", "Memory", "MemorySwap")}
        run["git_head"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        source_paths = ("scripts/checkpoint-2/measure.py", "scripts/checkpoint-2/summarize.py",
                        "scripts/checkpoint-2/prepare_tables.py", "sql/checkpoint-2-metrics.sql", "sql/data-skipping/settings.sql")
        run["source_sha256"] = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in source_paths}
        effective = query("SELECT name, value FROM system.settings WHERE name IN ("
                          + ",".join(f"'{name}'" for name in settings) + ") ORDER BY name")
        if {row["name"]: int(row["value"]) for row in effective} != settings:
            raise ValueError("Effective query settings differ from settings.sql")
        run["effective_settings"] = effective

        columns = query("SELECT name,type FROM system.columns WHERE database='nis_smoke' "
                        "AND table='hits' ORDER BY position")
        schema = ", ".join(f"`{c['name']}` {c['type']}" for c in columns)
        [expected_data] = query(FINGERPRINT + "file({file:String},Parquet,{schema:String})",
                                file="nis-checkpoint-1/hits_small.parquet", schema=schema)
        data_checks = {"parquet": expected_data}
        for name in ("nis_smoke.hits", *("nis_skipping." + table for table in VARIANTS.values())):
            [actual] = query(FINGERPRINT + name)
            if actual != expected_data or actual["rows"] != manifest["rows"] or actual["outside_sample"]:
                raise ValueError(f"Input fingerprint differs for {name}")
            data_checks[name] = actual
        write_json(output / "input-check.json", data_checks)
        definitions = {}
        for variant, table in VARIANTS.items():
            ddl = query(f"SHOW CREATE TABLE nis_skipping.{table}", raw=True)
            definitions[variant] = ddl
            (output / f"{variant}.sql").write_text(ddl)
            plan = query("EXPLAIN indexes = 1 " + probe, raw=True, database="nis_skipping", table=table)
            (output / f"{variant}.explain.txt").write_text(plan)
        validate_definitions(definitions)
        before = parts()
        if (len(before) != 2 or {p["table"] for p in before} != set(VARIANTS.values())
                or any(p["part_type"] != "Wide" or p["rows"] != manifest["rows"] for p in before)):
            raise ValueError("Expected one complete active Wide part per measured table")
        no_background_work()
        write_json(output / "parts-before.json", before)
        (output / "query.sql").write_text(probe)
        (output / "settings.sql").write_text(settings_text)
        write_json(output / "run.json", run)
        print(f"Q01; sample: {manifest['rows']} rows; expected: {run['expected_answer']}", flush=True)
        print("A: granularity 8192; C: 2048; one Wide part each; max_threads=2; query memory=3 GiB", flush=True)
        print(f"Warmups per variant: {args.warmups}; measured rounds: {args.repeats}; order: AC / CA", flush=True)
        answers = []
        with (output / "answers.jsonl").open("w") as stream:
            for item in entries:
                qid = query_id(run_id, item)
                [answer] = query(probe, qid=qid, database="nis_skipping", table=VARIANTS[item["variant"]])
                record = {**item, "query_id": qid, "answer": answer}
                stream.write(json.dumps(record) + "\n")
                stream.flush()
                answers.append(record)
                if answer != run["expected_answer"]:
                    raise ValueError(f"Unexpected answer for {qid}: {answer}")
                print(f"{item['phase']:7} {item['round']:2} {item['variant']}: {answer} OK", flush=True)
        no_background_work()
        after = parts()
        write_json(output / "parts-after.json", after)
        if before != after:
            raise ValueError("Active parts changed during the experiment")
        for variant, table in VARIANTS.items():
            if query(f"SHOW CREATE TABLE nis_skipping.{table}", raw=True) != definitions[variant]:
                raise ValueError("DDL changed during the experiment")
        metrics_sql = (ROOT / "sql/checkpoint-2-metrics.sql").read_text()
        for attempt in range(5):
            query("SYSTEM FLUSH LOGS")
            logs = query(metrics_sql, run_prefix=run_id + "-")
            if len(logs) == len(answers):
                break
            time.sleep(0.2)
        (output / "query-log.jsonl").write_text("".join(json.dumps(row) + "\n" for row in logs))
        by_id = {row["query_id"]: row for row in logs}
        measurements = []
        for answer in answers:
            log = by_id[answer["query_id"]]
            for name, value in settings.items():
                if name in log["settings"] and int(log["settings"][name]) != value:
                    raise ValueError(f"Unexpected logged setting {name}")
            if answer["phase"] == "measure":
                measurements.append({**{k: answer[k] for k in ("phase", "round", "variant", "query_id")},
                                     **{k: log[k] for k in (*METRICS, "user_cpu_time_us", "system_cpu_time_us", "has_cpu_events")}})
        (output / "measurements.jsonl").write_text("".join(json.dumps(row) + "\n" for row in measurements))
        run.update({"status": "complete", "finished_at_utc": datetime.now(timezone.utc).isoformat()})
        write_json(output / "run.json", run)
        print_summary(*write_summary(output))
    except Exception as error:
        run.update({"status": "failed", "error": str(error), "finished_at_utc": datetime.now(timezone.utc).isoformat()})
        write_json(output / "run.json", run)
        raise
    print("Saved:", output, flush=True)


if __name__ == "__main__":
    main()
