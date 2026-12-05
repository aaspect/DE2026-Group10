# DE2026-Group10

Group 10 project for the Data Engineering course (Fall 2026): analytics combining electricity prices, weather data, and historical consumption.

## Architecture

![Architecture diagram](docs/architecture.png)

Data flows through ClickHouse layers (`bronze` → `silver` → `gold`), orchestrated by Airflow, transformed with dbt ([dbt/](dbt/)), and visualised in Superset (read-only access to `gold`).

## Spec-Driven Development

Features are developed with [Spec Kit](https://github.com/github/spec-kit).

- Project principles: [.specify/memory/constitution.md](.specify/memory/constitution.md)
- Feature specs, plans and research: [specs/](specs/)

Workflow: `/speckit-specify` → `/speckit-clarify` → `/speckit-plan` → `/speckit-tasks` → `/speckit-analyze` → `/speckit-implement`.

Other commands: `/speckit-constitution` (update principles), `/speckit-checklist` (generate a quality checklist), `/speckit-converge` (add tasks for unbuilt work).

## LLM Disclosure

LLM coding assistants were used throughout this project. Links to individual chat sessions were not
kept, so LLM use is documented where the work itself is recorded:

- **Features built with Spec Kit** (Open-Meteo ingestion, the pipeline components, the weather
  proof of concept and the electricity prices pipeline): each spec opens with the original prompt
  (`Input`) and, where applicable, the clarifications agreed with the model (`Clarifications`), in
  [specs/](specs/). Example: [specs/003-weather-poc-e2e/spec.md](specs/003-weather-poc-e2e/spec.md).
- **Project planning**: the Project 2 work split and the task briefs used to start the grid,
  analytics and report work were drafted with Claude Code.
- **Other work** (grid pipeline, analytics queries, report): described in the pull requests that
  added it and in the project report.

## Quick Start for Testers

Follow these steps to run the whole project on your own computer, from an empty machine to
query results. It takes about 15 minutes, most of it the first image build.

### 1. Install the prerequisites

- **Docker Desktop** (macOS, Windows) or Docker Engine with Compose v2 (Linux). In Docker
  Desktop, open Settings → Resources and give it at least 4 GB of memory (8 GB is comfortable).
- **git** and **make**. On macOS, run `xcode-select --install` if they are missing. On Windows,
  run every command below inside WSL 2 (Ubuntu), with Docker Desktop's WSL integration on.
- Free ports `8080`, `8088`, `8123` and `5432`. If one is taken, change it in `.env` in step 3.

Check that Docker is running:

```bash
docker compose version
```

### 2. Get the code

```bash
git clone https://github.com/aaspect/DE2026-Group10.git
```

```bash
cd DE2026-Group10
```

### 3. Create the settings file

```bash
cp .env.example .env
```

The values in `.env` are local placeholders and need no changes. On Linux, also add your user
id so files written by Airflow belong to you:

```bash
echo "AIRFLOW_UID=$(id -u)" >> .env
```

### 4. Start the stack

```bash
make up
```

The first run builds the Airflow and Superset images, which takes several minutes. The command
returns when Postgres, ClickHouse, Airflow and Superset all report healthy. Check with:

```bash
make ps
```

### 5. Load the data

The three pipelines are paused when the stack starts. Switch them on:

```bash
docker compose exec airflow airflow dags unpause open_meteo_weather
```

```bash
docker compose exec airflow airflow dags unpause elering_prices
```

```bash
docker compose exec airflow airflow dags unpause elering_grid
```

Switching a pipeline on starts its latest scheduled run right away. Then load history, so every
example query has data. The queries need about 13 months of prices and grid data. Set
`end_date` to today's date (UTC) and `start_date` to about 13 months earlier:

```bash
docker compose exec airflow airflow dags trigger open_meteo_weather --conf '{"archive": true}'
```

```bash
docker compose exec airflow airflow dags trigger elering_prices --conf '{"start_date": "2025-11-01", "end_date": "2026-12-05"}'
```

```bash
docker compose exec airflow airflow dags trigger elering_grid --conf '{"start_date": "2025-11-01", "end_date": "2026-12-05"}'
```

### 6. Watch the runs

Open Airflow at <http://localhost:8080> and log in with `admin` / `admin`. Each pipeline should
show its runs turning green within a few minutes. The pipelines take turns on the dbt steps,
so one may wait in the queue while another builds. Click a run and open the **Graph** view to see
each task.

### 7. Check the data

```bash
docker compose exec clickhouse clickhouse-client --user pipeline --password pipeline --query "SELECT database, name, total_rows FROM system.tables WHERE database IN ('bronze', 'silver', 'gold') ORDER BY database, name"
```

Every gold table should have rows. With the dates above, `gold.fact_price` holds about 38,000
rows (4 bidding zones, hourly) and `gold.fact_grid` about 19,000.

### 8. Run the example queries

All six analytical queries from [docs/examples.sql](docs/examples.sql) in one go:

```bash
docker compose exec -T clickhouse clickhouse-client --user pipeline --password pipeline --multiquery --format PrettyCompactMonoBlock < docs/examples.sql
```

Queries 1 and 4 should match the results in [Analytical queries](#analytical-queries). The
others can differ. Query 3 moves with today's date. Queries 2 and 6 use observed weather, and a
fresh stack only has the last 7 days of it, while the saved results were run on a different
weather history.

### 9. Open the dashboard

Open Superset at <http://localhost:8088>, log in with `admin` / `admin`, and open
**Dashboards → Past weather**. It shows the last 7 days of observed weather.

### 10. Stop or clean up

```bash
make down
```

This stops the stack and keeps the data, so `make up` brings it back as it was. To delete all
data and start from scratch, run `make reset` instead.

### Troubleshooting

| Problem | Fix |
|---|---|
| `make up` fails with a port already in use | Change `AIRFLOW_PORT`, `SUPERSET_PORT`, `CLICKHOUSE_HTTP_PORT` or `POSTGRES_PORT` in `.env`, then run `make up` again. |
| `Cannot connect to the Docker daemon` | Start Docker Desktop and wait until it says it is running. |
| A container stops or restarts during a run | Docker is short of memory. Raise it in Docker Desktop → Settings → Resources. |
| A pipeline run fails | In Airflow, open the failed task and read its log. A failed ingest is often a temporary provider problem: trigger the run again. |
| A table does not exist after updating the code | New bronze tables are only created on a fresh data volume. Run `make reset`, then repeat from step 4. |

## Running the Stack

The stack runs locally with Docker Compose or Podman Compose (Postgres, ClickHouse, Airflow + dbt, Superset).

**Prerequisites**: Docker (Compose v2) or Podman (`podman-compose` / `podman compose`), `make`, at least 4 GB RAM (8 GB comfortable), and free ports `8080`, `8088`, `8123`, `5432` (configurable in `.env`).

```bash
cp .env.example .env   # local placeholders only (git-ignored); on Linux Docker also set AIRFLOW_UID=$(id -u)
make up                # build, start, and wait until all services are healthy
```

`Makefile` auto-detects `docker compose`, `podman-compose`, or `podman compose` (override via `COMPOSE=...`). On rootless Podman, `AIRFLOW_UID=0` is set automatically unless defined in `.env`.

| Command | What it does |
|---|---|
| `make up` / `make down` | Start (and wait until healthy) or stop the stack (data is kept). |
| `make reset` | Stop the stack and delete all warehouse and metadata volumes. |
| `make ps` / `make logs` | Show service health or follow all service logs. |
| `make dbt-debug` / `make dbt-build` | Verify dbt connection or build and test all dbt models. |
| `make lint` / `make format` / `make test` | Lint, format, and test Python code. |

| Service | URL | Default login (`.env`) |
|---|---|---|
| Airflow | <http://localhost:8080> | `AIRFLOW_ADMIN_USER` / `AIRFLOW_ADMIN_PASSWORD` (`admin` / `admin`) |
| Superset | <http://localhost:8088> | `SUPERSET_ADMIN_USER` / `SUPERSET_ADMIN_PASSWORD` (`admin` / `admin`) |
| ClickHouse (HTTP) | <http://localhost:8123> | `CLICKHOUSE_USER` / `CLICKHOUSE_PASSWORD` (`pipeline` / `pipeline`) |
| Postgres | `localhost:5432` | `POSTGRES_USER` / `POSTGRES_PASSWORD` (`postgres` / `postgres`) |

## Pipelines & Documentation

- **Weather pipeline (Open-Meteo)**: [docs/weather.md](docs/weather.md)
- **Electricity prices pipeline (Elering)**: [docs/prices.md](docs/prices.md)
- **Grid pipeline (Elering)**: [docs/grid.md](docs/grid.md)
- **Data dictionary**: bronze, silver, gold, and mart schemas — [infra/README.md](infra/README.md)
- **Warehouse DDL & models**: ClickHouse init scripts in [infra/clickhouse/init/](infra/clickhouse/init/) and dbt models in [dbt/models/](dbt/models/)
- **Example queries**: [docs/examples.sql](docs/examples.sql)

## Airflow DAGs and dbt lineage

Successful runs in Airflow (graph view):

**Weather (`open_meteo_weather`)**
![open_meteo_weather DAG](docs/img/airflow_open_meteo_weather.png)

**Electricity prices (`elering_prices`)**
![elering_prices DAG](docs/img/airflow_elering_prices.png)

**Grid (`elering_grid`)**
![elering_grid DAG](docs/img/airflow_elering_grid.png)

**dbt lineage (bronze → silver → gold)**
![dbt lineage](docs/img/dbt_lineage.png)

## Analytical queries

All queries run on the gold layer: [docs/examples.sql](docs/examples.sql). Results are saved in [docs/md/](docs/md/).

1. **Cheapest 3-hour window for 10 kWh (EE, 2026-09-15)**: [SQL](docs/examples.sql#L1) · [result](docs/md/query1.md)
   Cheapest window started at 14:00 local time, 75.10 €/MWh; 10 kWh costs €0.75.
2. **Weather vs price and renewable production**: [SQL](docs/examples.sql#L23) · [result](docs/md/query2.md)
   Wind and radiation track renewable (0.80) and solar production (0.92) closely, but lower the price only weakly (−0.32, −0.29).
3. **Daily consumption vs same weekday last year and 4-week average**: [SQL](docs/examples.sql#L46) · [result](docs/md/query3.md)
   Early December consumption (26–29k MWh/day) is above both last year and the 4-week average.
4. **Best hours to sell to the grid, per season**: [SQL](docs/examples.sql#L67) · [result](docs/md/query4.md)
   Evenings (18:00–22:00) are the most expensive in spring, summer and autumn; winter peaks at 09:00–10:00 and 17:00, at about 170 €/MWh.
5. **Plan accuracy vs actual, by month and hour**: [SQL](docs/examples.sql#L84) · [result](docs/md/query5.md)
   Typical plan error is about 60 MW; it is largest around midday from spring to autumn, up to 235 MW (October, 14:00).
6. **Renewable potential by month**: [SQL](docs/examples.sql#L97) · [result](docs/md/query6.md)
   Radiation peaks in June–July around 13:00–14:00; wind is strongest in December (5.1 m/s) and weakest in June (3.2 m/s).
