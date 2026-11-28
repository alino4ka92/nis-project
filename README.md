# ClickHouse: отсечение данных

**Задание:** [P12-A](https://distsys.ru/osukhoroslov/nis2/src/branch/main/project-tasks/p12-a-clickhouse-data-skipping.md)

**Участники:**

- Еремина Ксения Дмитриевна
- Балабекян Андрей Александрович (V0S7ER)
- Поливин Никита Евгеньевич

## Запуск

Нужны Docker Compose и Python 3.11+. [Команды запуска](docker/checkpoint-1/README.md), настройки — в [compose.yaml](compose.yaml). Датасет создаётся локально из всех 100 частей ClickBench с отбором по хешу.

## Материалы

- [Проект](nis/project.md), [план эксперимента](nis/experiment-plan.md), [КТ-1](nis/checkpoints/01.md).
- [План КТ-2](checkpoint-2-plan-ru.md) — первое сравнение, задачи участников и материалы сдачи.
- [Технические проверки](nis/technical-checks.md) и [результат запуска бенчмарка](artifacts/checkpoint-1/benchmark/run.tsv).
- [Проверка пяти метрик](artifacts/checkpoint-1/metrics/README.md): ответы проверочного запроса, измерения, `EXPLAIN` и сводка повторов.
- [Создание четырёх таблиц, запросы и настройки сравнения](sql/data-skipping/README.md).
- [Код](scripts/checkpoint-1/), [SQL](sql/), [манифест датасета](artifacts/checkpoint-1/clickbench-sample.json). Данные хранятся в Docker volume и `.local/`.
- [Состояние](nis/status.md), [результаты](nis/results.md), [финальная сдача](nis/final.md).
