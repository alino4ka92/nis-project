# ClickHouse: отсечение данных

**Задание:** [P12-A](https://distsys.ru/osukhoroslov/nis2/src/branch/main/project-tasks/p12-a-clickhouse-data-skipping.md)

**Участники:**

- Еремина Ксения Дмитриевна
- Балабекян Андрей Александрович (V0S7ER)
- Поливин Никита Евгеньевич

## Запуск

Нужны Docker Compose и Python 3.11+. [Команды запуска](docker/checkpoint-1/README.md), настройки — в [compose.yaml](compose.yaml). Датасет создаётся локально из всех 100 частей ClickBench с отбором по хешу.

### КТ-2. Подготовка таблиц

Запустите ClickHouse из корня репозитория.

```bash
docker compose up --wait clickhouse
```

Если `.local/data/checkpoint-1-all/` ещё не содержит `hits_small.parquet`, `sample-manifest.json` и `reference.json`, подготовьте их один раз.

```bash
docker compose run --rm --build download
docker compose run --rm --build prepare
```

Создайте четыре варианта и проверьте их по одному Parquet.

```bash
python3 scripts/checkpoint-2/prepare_tables.py
```

Скрипт сверяет SHA-256 с манифестом в Git, при необходимости загружает исходную таблицу и готовит варианты A и C, затем B и D. При повторном запуске проверяются существующие таблицы. Результаты сохраняются в `.local/results/checkpoint-2/`.

Для первого сравнения используются `nis_skipping.by_counter_8192` (A) и `nis_skipping.by_counter_2048` (C). [Результаты подготовки и проверки Q01](./artifacts/checkpoint-2/preparation/README.md) · [Отчёт КТ-2](./nis/checkpoints/02.md)

## Материалы

- [Проект](nis/project.md), [план эксперимента](nis/experiment-plan.md), [КТ-1](nis/checkpoints/01.md).
- [План КТ-2](checkpoint-2-plan-ru.md) — первое сравнение, задачи участников и материалы сдачи.
- [Технические проверки](nis/technical-checks.md) и [результат запуска бенчмарка](artifacts/checkpoint-1/benchmark/run.tsv).
- [Проверка пяти метрик](artifacts/checkpoint-1/metrics/README.md): ответы проверочного запроса, измерения, `EXPLAIN` и сводка повторов.
- [Создание четырёх таблиц, запросы и настройки сравнения](sql/data-skipping/README.md).
- [Код](scripts/checkpoint-1/), [SQL](sql/), [манифест датасета](artifacts/checkpoint-1/clickbench-sample.json). Данные хранятся в Docker volume и `.local/`.
- [Состояние](nis/status.md), [результаты](nis/results.md), [финальная сдача](nis/final.md).
