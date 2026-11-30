"""Check eight source answers and capture a diagnostic Q01 plan and read volume for A/C."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "sql/data-skipping"
TABLES = ("by_counter_8192", "by_counter_2048")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--client", nargs="+", default=["docker", "compose", "exec", "-T",
                                                      "clickhouse", "clickhouse-client"])
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text())
    settings = []
    for statement in (SQL / "settings.sql").read_text().strip().rstrip(";").split(";"):
        name, value = statement.strip().removeprefix("SET ").split("=", 1)
        settings.append(f"--{name.strip()}={value.strip()}")

    def query(statement, *options, fmt="JSONEachRow"):
        result = subprocess.run(
            [*args.client, *settings, *options, "--format", fmt, "--query", statement],
            stdout=subprocess.PIPE, text=True, check=True,
        ).stdout
        if fmt == "TSVRaw":
            return result
        return [json.loads(line) for line in result.splitlines()]

    def check_answer(sql, database, table, expected, *options):
        [row] = query(sql, "--param_database", database, "--param_table", table, *options)
        actual = {key: int(row[key]) for key in ("matched_rows", "width_sum")}
        if any(value != expected[key] for key, value in actual.items()):
            raise ValueError(f"{database}.{table}: {actual} differs from {expected}")
        return actual

    answers = {}
    paths = sorted((SQL / "queries").glob("Q*.sql"))
    for path in paths:
        key = path.stem[:3]
        sql = path.read_text()
        expected = reference["answers"][key]
        if hashlib.sha256(sql.encode()).hexdigest() != expected["sql_sha256"]:
            raise ValueError(f"Regenerate the reference after changing {path.name}")
        answers[key] = check_answer(sql, "nis_smoke", "hits", expected)
    if answers.keys() != reference["answers"].keys():
        raise ValueError("The SQL files and reference cover different queries")

    sql = (SQL / "queries/Q01-counter_eq.sql").read_text()
    [build] = query("SELECT version() AS version, "
                    "(SELECT value FROM system.build_options WHERE name='VERSION_GITHASH') AS git_hash")
    plans = {}
    variants = {}
    for table in TABLES:
        parts = query(
            "SELECT name, rows, marks, bytes_on_disk FROM system.parts "
            f"WHERE active AND database='nis_skipping' AND table='{table}'"
        )
        if len(parts) != 1 or int(parts[0]["rows"]) != reference["rows"]:
            raise ValueError(f"{table}: expected one active part containing the full sample")
        ddl = query(f"SHOW CREATE TABLE nis_skipping.{table}", fmt="TSVRaw")
        plans[table] = query("EXPLAIN indexes = 1 " + sql, "--param_database", "nis_skipping",
                             "--param_table", table, fmt="TSVRaw")
        qid = "nis-kt2-q01-" + uuid4().hex
        actual = check_answer(sql, "nis_skipping", table, answers["Q01"], "--query_id", qid)
        query("SYSTEM FLUSH LOGS")
        [reads] = query(
            "SELECT read_rows, read_bytes FROM system.query_log WHERE type='QueryFinish' "
            f"AND is_initial_query AND exception_code=0 AND query_id='{qid}'"
        )
        variants[table] = {
            "query_id": qid, "answer": actual, "read_rows": int(reads["read_rows"]),
            "read_bytes": int(reads["read_bytes"]), "parts": parts, "ddl": ddl.strip(),
        }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    for table, plan in plans.items():
        (args.output_dir / f"{table}.explain.txt").write_text(plan)
    result = {"build": build, "sample_sha256": reference["sample_sha256"],
              "source_answers": answers, "q01": variants}
    (args.output_dir / "clickhouse.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
