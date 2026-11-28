"""Prepare the four local ClickBench tables and save the evidence for checkpoint 2."""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "sql/data-skipping"
VARIANTS = {
    "A": "by_counter_8192", "C": "by_counter_2048",
    "B": "by_user_2048", "D": "by_user_8192",
}
SOURCE = "nis_smoke.hits"
PARQUET = "nis-checkpoint-1/hits_small.parquet"
FINGERPRINT = """
    SELECT count() AS rows, uniqExact(CounterID) AS distinct_counters,
           uniqExact(UserID) AS distinct_users,
           countIf(xxHash64(toString(toUInt64(WatchID))) % 100 != 0) AS outside_sample,
           hex(sumWithOverflow(cityHash64(*))) AS row_hash_sum_hex,
           hex(groupBitXor(cityHash64(*))) AS row_hash_xor_hex
    FROM """
PROFILE = """
    SELECT CounterID, EventDate, count() AS matched_rows, sum(ResolutionWidth) AS width_sum
    FROM {} WHERE CounterID IN (62, 3922, 251755)
    GROUP BY CounterID, EventDate ORDER BY CounterID, EventDate"""


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def checkpoint_1_reference(name):
    return json.loads(subprocess.check_output(
        ["git", "show", f"HEAD:artifacts/checkpoint-1/{name}.json"], cwd=ROOT
    ))


def write_tsv(path, records):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=records[0], dialect="excel-tab", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def verify_source(data_dir, context):
    manifest = checkpoint_1_reference("clickbench-sample")
    reference = checkpoint_1_reference("clickbench-reference")
    sample = data_dir / manifest["sample_file"]
    with sample.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != manifest["sample_sha256"]:
        raise ValueError(f"{sample}: SHA-256 {digest} differs from the checkpoint-1 manifest")

    # Reuse the checkpoint-1 loader while keeping its generated manifests separate from the references.
    with TemporaryDirectory() as temporary:
        subprocess.run([sys.executable, str(ROOT / "scripts/checkpoint-1/verify.py"), *context,
                        "--data-dir", str(data_dir), "--artifacts-dir", temporary], check=True)
        for name, expected in [("clickbench-sample", manifest), ("clickbench-reference", reference)]:
            if read_json(Path(temporary) / f"{name}.json") != expected:
                raise ValueError(f"{name} differs from the checkpoint-1 reference")
        source_check = read_json(Path(temporary) / "clickbench-check.json")
    return manifest, reference, source_check


def verify_container_file(docker, sample, digest):
    # A restored table can exist without its source file in ClickHouse's user_files directory.
    container_file = "/var/lib/clickhouse/user_files/" + PARQUET
    exists = subprocess.run([*docker, "exec", "nis-clickhouse", "test", "-f", container_file])
    if exists.returncode == 1:
        directory = container_file.rsplit("/", 1)[0]
        subprocess.run([*docker, "exec", "nis-clickhouse", "mkdir", "-p", directory], check=True)
        subprocess.run([*docker, "cp", str(sample), "nis-clickhouse:" + container_file], check=True)
    else:
        exists.check_returncode()
    checksum = subprocess.check_output([*docker, "exec", "nis-clickhouse", "sha256sum", container_file], text=True)
    if checksum.split()[0] != digest:
        raise ValueError(f"{container_file} differs from the checked input Parquet")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", help="Docker context of the local Compose stand")
    parser.add_argument("--data-dir", type=Path, default=ROOT / ".local/data/checkpoint-1-all")
    parser.add_argument("--output-dir", type=Path, help="new directory for the verified snapshot")
    args = parser.parse_args()
    started = datetime.now(timezone.utc)
    output = args.output_dir or ROOT / ".local/results/checkpoint-2" / started.strftime("%Y%m%dT%H%M%S%fZ")
    if output.exists():
        parser.error(f"Choose a new output directory: {output} already exists")
    context = ["--context", args.context] if args.context else []
    docker = ["docker", *context]
    manifest, reference, source_check = verify_source(args.data_dir, context)
    digest = manifest["sample_sha256"]
    verify_container_file(docker, args.data_dir / manifest["sample_file"], digest)

    def query(sql, output_format="JSONEachRow", **parameters):
        command = [*docker, "exec", "-i", "nis-clickhouse", "clickhouse-client",
                   "--multiquery", "--format", output_format, "--max_threads", "2",
                   "--max_insert_threads", "2", "--max_memory_usage", "3221225472",
                   "--output_format_json_quote_64bit_integers", "0"]
        for name, value in parameters.items():
            command.extend(["--param_" + name, value])
        return subprocess.run(command, input=sql, capture_output=True, text=True, check=True).stdout

    def records(sql, **parameters):
        return [json.loads(line) for line in query(sql, **parameters).splitlines()]

    def fingerprint(table, **parameters):
        return records(FINGERPRINT + table, **parameters)[0]

    def disk():
        return records("SELECT name, total_space, free_space, unreserved_space FROM system.disks "
                       "WHERE name = 'default'")[0]

    columns = records("SELECT name, type FROM system.columns "
                      "WHERE database = 'nis_smoke' AND table = 'hits' ORDER BY position")
    if len(columns) != manifest["columns"]:
        raise ValueError("Unexpected column count in nis_smoke.hits")
    schema = ", ".join(f"`{column['name']}` {column['type']}" for column in columns)
    parquet_table = "file({file:String}, Parquet, {schema:String})"
    parquet_params = {"file": PARQUET, "schema": schema}
    expected = fingerprint(parquet_table, **parquet_params)
    source = fingerprint(SOURCE)
    if source != expected:
        raise ValueError(f"Full-row check differs between Parquet and {SOURCE}: {expected} vs {source}")
    profile = records(PROFILE.format(parquet_table), **parquet_params)
    if profile != records(PROFILE.format(SOURCE)):
        raise ValueError("Per-day counts or sums differ between Parquet and nis_smoke.hits")
    group_sizes = {}
    for key in ("CounterID", "UserID"):
        group_sizes[key] = records(f"""
            SELECT count() AS groups, max(n) AS largest_group_rows,
                   countIf(n < 2048) AS below_2048,
                   countIf(n >= 2048 AND n < 8192) AS from_2048_to_8191,
                   countIf(n >= 8192) AS at_least_8192
            FROM (SELECT count() AS n FROM {parquet_table} GROUP BY {key})""", **parquet_params)[0]

    before = disk()
    print(f"Available before preparing variants: {before['unreserved_space']:,} bytes", flush=True)
    query("CREATE DATABASE IF NOT EXISTS nis_skipping")
    stage = "nis_kt2_prepare_" + uuid4().hex
    ddl = (SQL / "create-tables.sql").read_text()
    variant_checks = {}
    definitions = []
    query(f"CREATE DATABASE {stage}")
    try:
        # Load each new table privately. Publish it only after the complete insert and checks.
        query(ddl.replace("nis_skipping", stage))
        for letter, name in VARIANTS.items():
            table = "nis_skipping." + name
            scratch = f"{stage}.{name}"
            present = query(f"EXISTS TABLE {table}", "TSV").strip() == "1"
            row_count = 0
            if present:
                actual_ddl = query(f"SHOW CREATE TABLE {table}", "TSVRaw")
                wanted_ddl = query(f"SHOW CREATE TABLE {scratch}", "TSVRaw")
                if actual_ddl.splitlines()[1:] != wanted_ddl.splitlines()[1:]:
                    raise ValueError(f"{table} exists with a different schema or settings")
                row_count = int(query(f"SELECT count() FROM {table}", "TSV"))
            target = table if row_count else scratch
            print(f"{letter}  {table}  {'checking existing rows' if row_count else 'loading sample'}", flush=True)
            if not row_count:
                query(f"INSERT INTO {scratch} SELECT * FROM {SOURCE}")
            if fingerprint(target) != expected:
                raise ValueError(f"Full-row check failed for {target}")
            active = int(query("SELECT count() FROM system.parts WHERE active "
                               "AND database = {db:String} AND table = {name:String}", "TSV",
                               db=target.split(".")[0], name=name))
            if active > 1:
                query(f"OPTIMIZE TABLE {target} FINAL")
            if not row_count:
                if present:
                    query(f"EXCHANGE TABLES {scratch} AND {table}")
                else:
                    query(f"RENAME TABLE {scratch} TO {table}")
            variant_checks[letter] = {"table": table, "data": fingerprint(table)}
            if variant_checks[letter]["data"] != expected:
                raise ValueError(f"Final full-row check failed for {table}")
            definitions.append(query(f"SHOW CREATE TABLE {table}", "TSVRaw").rstrip() + ";")
    finally:
        query(f"DROP DATABASE {stage} SYNC")

    table_filter = "database = 'nis_skipping' AND table IN (" + ", ".join(f"'{n}'" for n in VARIANTS.values()) + ")"
    parts = records(f"""
        SELECT table, name, part_type, rows, marks, marks_bytes, primary_key_size,
               data_compressed_bytes, data_uncompressed_bytes, bytes_on_disk
        FROM system.parts WHERE active AND {table_filter} ORDER BY table, name""")
    if (len(parts) != len(VARIANTS) or {p["table"] for p in parts} != set(VARIANTS.values())
            or any(p["part_type"] != "Wide" or p["rows"] != reference["rows"] for p in parts)):
        raise ValueError(f"Expected one complete active Wide part per table: {parts}")
    sizes = [part["bytes_on_disk"] for part in parts]
    print(f"Active tables: {sum(sizes):,} bytes; one additional largest part: {max(sizes):,} bytes", flush=True)
    merges = int(query(f"SELECT count() FROM system.merges WHERE {table_filter}", "TSV"))
    mutations = int(query(f"SELECT count() FROM system.mutations WHERE NOT is_done AND {table_filter}", "TSV"))
    if merges or mutations:
        raise ValueError(f"Background work still active: {merges} merges, {mutations} mutations")

    settings = (SQL / "settings.sql").read_text()
    q01 = (SQL / "queries/Q01-counter_eq.sql").read_text()
    for letter in ("A", "C"):
        answer = records(settings + "\n" + q01, database="nis_skipping", table=VARIANTS[letter])[0]
        if answer != reference["expected"]:
            raise ValueError(f"Q01 on {letter}: {answer} differs from {reference['expected']}")
        variant_checks[letter]["q01"] = answer
    setting_names = [line.split()[1] for line in settings.splitlines() if line.startswith("SET ")]
    effective = records(settings + "\nSELECT name, value FROM system.settings WHERE name IN ("
                        + ", ".join(f"'{name}'" for name in setting_names) + ") ORDER BY name")
    resources = source_check["resources"]
    result = {
        "started_utc": started.isoformat(), "server_version": source_check["server_version"],
        "docker": {k: resources[k] for k in ("architecture", "cpus", "memory_bytes")},
        "sample_sha256": digest, "columns": len(columns), "parquet": expected, "source": source,
        "variants": variant_checks, "q01_expected_from_python": reference["expected"],
        "q01_settings": {row["name"]: row["value"] for row in effective},
        "active_merges": merges, "unfinished_mutations": mutations, "group_sizes": group_sizes,
        "disk_before_variants": before, "disk_after_variants": disk(),
        "source_table_bytes": resources["table_bytes"],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temporary:
        snapshot = Path(temporary) / "preparation"
        snapshot.mkdir()
        (snapshot / "checks.json").write_text(json.dumps(result, indent=2) + "\n")
        write_tsv(snapshot / "parts.tsv", parts)
        write_tsv(snapshot / "parquet-profile.tsv", profile)
        (snapshot / "tables.sql").write_text("\n\n".join(definitions) + "\n")
        snapshot.rename(output)
    print(f"Four tables verified; results in {output}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.stderr or str(error))
