# Нагрузка Q01–Q08 и проверка Q01 на A и C

Каждый запрос возвращает число отобранных событий и сумму ширин экрана. Эталон вычисляется по исходному Parquet в DuckDB. В ClickHouse те же восемь файлов SQL выполняются на `nis_smoke.hits`. Для Q01 дополнительно проверяются варианты A и C, план чтения и запись завершённого запроса в `system.query_log`.

## Как повторить

Команды выполняются из корня репозитория. Нужны Python 3.11+ и командный стенд ClickHouse 26.9.27.3. Для независимого расчёта установить DuckDB в окружение Python:

```bash
python3 -m venv .local/kt2-python
.local/kt2-python/bin/pip install duckdb==1.4.3
data=.local/data/checkpoint-1-all
out=.local/results/kt2-workload
.local/kt2-python/bin/python scripts/checkpoint-2/profile.py \
  "$data/hits_small.parquet" --output "$out/reference.json"
```

Если выборки ещё нет, сначала выполнить `docker compose run --rm --build download` и `docker compose run --rm --build prepare`. Скрипт профилирования сверяет SHA-256 с [манифестом КТ-1](../../checkpoint-1/clickbench-sample.json). В Parquet дата записана числом дней от 1970-01-01, а URL — последовательностью байтов. Для Q03 DuckDB восстанавливает дату, для Q07 ищет буквальную строку ASCII `google` с учётом регистра.

Дальнейшие команды предполагают заполненные командные таблицы `nis_smoke.hits`, `nis_skipping.by_counter_8192` и `nis_skipping.by_counter_2048`. На пустом стенде их можно подготовить так:

```bash
docker compose up --wait clickhouse
python3 scripts/checkpoint-1/verify.py --artifacts-dir .local/results/kt2-source-check
docker compose exec -T clickhouse clickhouse-client --multiquery < sql/data-skipping/create-tables.sql
for table in by_counter_8192 by_counter_2048; do
  docker compose exec -T clickhouse clickhouse-client \
    --query "INSERT INTO nis_skipping.$table SELECT * FROM nis_smoke.hits SETTINGS max_threads=2, max_insert_threads=1, max_memory_usage=3221225472"
  docker compose exec -T clickhouse clickhouse-client \
    --query "OPTIMIZE TABLE nis_skipping.$table FINAL"
done
```

После подготовки выполнить проверку. Эту команду можно повторять на тех же таблицах:

```bash
python3 scripts/checkpoint-2/check_workload.py \
  --reference "$out/reference.json" --output-dir "$out"
```

В каталоге результата появятся независимый эталон, ответы ClickHouse, DDL и состояние активных частей, идентификаторы двух диагностических запусков с объёмом чтения и текст каждого плана. Для штатного клиента вне Docker можно добавить `--client clickhouse-client`. Скрипт проверяет совпадение ответов и хешей SQL и останавливается при расхождении. Для вывода о времени Никита проводит отдельную серию с прогревом и повторами.
