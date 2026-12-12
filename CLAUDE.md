# CLAUDE.md

Réponds toujours en français.

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Daily pipeline: French government fuel-price open-data API → CSV → PostgreSQL → dbt models/tests → Power BI dashboard + FastAPI REST API. Code, identifiers, comments, SQL objects and commit messages are written in **French** (e.g. `collecte`, `chargement`, `prix`, `carburant`); keep that convention. The README is in English.

## Commands

```bash
# Setup (Windows, without Docker)
python -m venv .venv && .venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install pytest httpx          # test deps are not in requirements.txt (CI installs them separately)

# Python tests (pytest.ini sets pythonpath=src, testpaths=tests)
python -m pytest -v
python -m pytest tests/test_api.py::test_carburant_inconnu_renvoie_422 -v

# Pipeline: collect → load → dbt build (exits 1 if dbt fails)
python src/pipeline.py
python src/collecte.py            # collection only, writes data/raw/prix_YYYY-MM-DD_HHhMM.csv
python src/chargement.py          # reloads ALL data/raw/prix_*.csv (idempotent)

# API
uvicorn api:app --reload --app-dir src     # http://127.0.0.1:8000/docs

# dbt (run from dbt_carburants/; profiles.yml lives in the project dir and reads PG* env vars)
cd dbt_carburants && dbt build
dbt build --select stg_prix+               # one model and its descendants
dbt test --select assert_prix_dans_plage   # one data test
dbt source freshness

# Docker (DB exposed on host port 5433, not 5432)
docker compose up -d db
docker compose run --rm pipeline
docker compose up -d api
```

DB credentials come from `.env` (copy `.env.example`); `chargement.connexion()` loads it and is the single connection helper reused by `api.py`. `pipeline.py` loads `.env` into the environment before invoking dbt programmatically via `dbtRunner`.

## Architecture

- `src/collecte.py` — one call to the API's JSON export endpoint; reshapes wide (one `<fuel>_prix`/`<fuel>_maj` column per fuel) to long format (one row per station × fuel), drops non-numeric, out-of-range (0.50–4 €) and duplicate prices, writes a timestamped CSV. The API only returns *current* prices, so history exists only because collection runs daily.
- `src/chargement.py` — reads every CSV in `data/raw/`, upserts `stations` (keeping the most recent collection's info) and inserts `prix` with `ON CONFLICT DO NOTHING` on PK `(id_station, carburant, date_collecte)`. Inserts are batched (`TAILLE_PAQUET = 10_000`) with a commit per batch. Postal/department/region codes must be read as strings (leading zeros).
- `sql/01_schema.sql`, `sql/02_vue_prix_actuels.sql` — schema and the `v_prix_actuels` view (latest collection only, prices updated within 7 days). These files are also mounted as Docker init scripts and run in CI before dbt, so schema changes must be made here.
- `src/api.py` — FastAPI reading `v_prix_actuels` with raw SQL via psycopg 3 (`dict_row`). Fuels are a closed `Carburant` enum (invalid → 422). `tests/test_api.py` only exercises validation paths that never touch the DB; `tests/test_collecte.py` tests reshaping/quality functions without network.
- `dbt_carburants/` — sources are the raw `stations`/`prix` tables; staging models are views in schema `staging`, marts are tables in schema `marts` (custom `generate_schema_name` macro drops the default `analytics_` prefix). Thresholds are dbt vars in `dbt_project.yml` (`jours_peremption`, `prix_min`, `prix_max`).
- CI (`.github/workflows/tests.yml`) has two jobs: pytest, and a dbt job that spins up Postgres 16, runs the two SQL files plus `dbt_carburants/ci/donnees_test.sql` (fixture data), then `dbt build`. When changing models or tests, make sure the fixture data still satisfies them.

## Cross-file invariants

Business rules are duplicated across layers; change them together:
- **7-day staleness**: `sql/02_vue_prix_actuels.sql` and dbt var `jours_peremption`. The singular test `tests/assert_meme_resultat_que_vue_api.sql` checks that `fct_prix_actuels` matches the API view, so diverging logic will fail `dbt build`.
- **0.50–4 € price range**: `collecte.controler_qualite` and dbt vars `prix_min`/`prix_max`.
- **Fuel list** (`gazole, sp95, sp98, e10, e85, gplc`): `collecte.CARBURANTS`, the `Carburant` enum in `api.py`, and the `accepted_values` test on `stg_prix.carburant` in `dbt_carburants/models/staging/_staging.yml`.
- **Collection day in Paris time**: PostgreSQL `date_collecte` is a naive Paris timestamp, BigQuery `prix_brut` timestamps are true UTC instants. In dbt, `jour_collecte` and the 7-day cutoff must go through the `jour_paris` / `moins_jours` macros (dispatched per warehouse, `dbt build --target bigquery`), never a plain `::date` or `date()` in UTC.
