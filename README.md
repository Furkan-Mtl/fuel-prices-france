# French Fuel Prices: From Open Data API to Power BI

[![Tests](https://github.com/Furkan-Mtl/fuel-prices-france/actions/workflows/tests.yml/badge.svg)](https://github.com/Furkan-Mtl/fuel-prices-france/actions/workflows/tests.yml)

> Personal project built with **Python, FastAPI, PostgreSQL, SQL, dbt, Power BI, Docker, Git and GitHub Actions**

An end-to-end data pipeline that collects the prices of every fuel station in France every day, stores them in PostgreSQL, transforms and tests them with dbt, turns them into a three-page Power BI dashboard and exposes them through a REST API.

![Dashboard overview](images/page1-vue-ensemble.png)

## Business questions

1. How much does each fuel cost today in France, and how do regions compare with the national median?
2. Where are the cheapest stations in a given region?
3. How reliable is the data: how many prices are out of date, and does the collection run every day?

## Architecture

```
Open data API (data.economie.gouv.fr)
        │  daily: GitHub Actions (07:23 UTC) or Windows Task Scheduler
        ▼
collecte.py : reshape to long format + quality checks ──► data/raw/*.csv
        │                                             └─► Parquet, branch `donnees` ──► BigQuery `prix_brut`
        │
        ▼
chargement.py : idempotent batch load (ON CONFLICT) ──► PostgreSQL
                                                   ├─ stations
                                                   ├─ prix (history)
                                                   └─ v_prix_actuels (view)
        │
        ├──► dbt : staging views, tested marts ──► schemas staging / marts
        ├──► Power BI (star schema, DAX measures, 3 report pages, saved as PBIP)
        └──► api.py : REST API (FastAPI) on current prices
```

## What I built

**Collection (Python, Requests, Pandas)**
- The API only returns *current* prices so the script runs every day to build a price history.
- The data is reshaped into a long format: one row per station and per fuel (9,800 stations and 31,000 prices per collection).
- Quality checks run before saving: non-numeric prices, prices outside 0.50–4 € and duplicates are counted, then removed.
- The collection time is always Paris time (`zoneinfo`), whatever the time zone of the machine (GitHub Actions and Docker run in UTC).
- Each collection is also saved as a Parquet file with a fixed schema (codes kept as text, timestamps with the Europe/Paris time zone, zstd compression), ready to be read by BigQuery.
- The API writes price update times as Paris time followed by a wrong `+00:00` offset (checked on the history: read as UTC, some prices would be updated after the collection). The Parquet files store them as Paris time.

**Storage (PostgreSQL)**
- Two tables, `stations` and `prix`, with a composite primary key `(id_station, carburant, date_collecte)`.
- The load is idempotent: running the pipeline twice never creates duplicates (`ON CONFLICT DO NOTHING` / `DO UPDATE`).
- Rows are sent in batches of 10,000, each committed separately: the full history (over 1.1 million prices) loads without the connection timing out.
- The view `v_prix_actuels` keeps the latest collection only and excludes prices not updated for more than 7 days.
- Credentials live in a `.env` file that is never committed.

**SQL analysis** (`sql/03_analyses.sql`)
- Mean vs median per fuel, gazole price by region, cheapest stations, regional spread, cheapest station per region (`ROW_NUMBER`), share of stale prices (`FILTER`), using CTEs and window functions.

**Transformations and data tests (dbt)** (`dbt_carburants/`)
- Staging models clean and type the raw tables (`stg_stations`, `stg_prix`) and flag stale prices.
- Mart tables: `fct_prix_actuels` (current prices), `mart_ecart_region` (regional median vs national median, in cents) and `mart_qualite_collecte` (number of prices and stale-price share per collection day and fuel).
- 24 data tests: unique and not null keys, accepted fuel values, every price linked to a known station, prices between 0.50 and 4 €, one current price per station and fuel, one row per day and fuel in `mart_prix_jour`, a check that the latest daily median equals the national median of `mart_ecart_region`, and a check that dbt and the API view return the same number of prices.
- Source freshness check: a warning if no collection has arrived for more than 26 hours.
- The thresholds (7 days, 0.50–4 €) are dbt variables, defined once in `dbt_project.yml`.

**Power BI dashboard** (`powerbi/`)
- Star schema: `Prix` fact table, `Stations` and `Calendrier` dimensions.
- DAX measures with variables (latest collection, current median, gap to the national median, stale-price share, cheapest and most expensive region).
- Map colour classes computed in DAX with percentiles (`PERCENTILEX.INC`): cheapest 20 %, middle, most expensive 20 %, so that outliers do not flatten the scale.
- Custom theme (`theme_furkan_mutlu.json`) and one colour rule on every page: blue for neutral figures, green, orange and red only when a value is judged (cheaper or more expensive than the national median, stale-price thresholds).
- Visual interactions are set so that a click on the map does not filter the national KPIs or the price trend.
- The report is saved as a **Power BI Project (PBIP)**: the report definition (PBIR, JSON) and the semantic model (TMDL) are plain text files, so every change is versioned and reviewable in Git. The `.pbix` file is kept alongside for a quick download.

| Page | Content |
| --- | --- |
| Overview | 4 KPIs (median price of gazole and SP95-E10, stations with an up-to-date price, latest collection), gap to the national median by region, price trend of the four main fuels, map of every station |
| Regional comparison | Cheapest and most expensive region, gap between them, national median, region × fuel matrix coloured by gap to the national median, cheapest stations of a region with the update time of each price |
| Data quality | Number of collections, overall stale-price share, stations with an up-to-date price, data tests, stale-price share per fuel with thresholds, collections per day on a continuous date axis so that a missed day shows up as a gap |

![Regional comparison](images/page2-regions.png)

**REST API (FastAPI)** (`src/api.py`)
- Reads the `v_prix_actuels` view, so the API and the dashboard use the same "current price" rule.
- Parameters are validated by FastAPI (an unknown fuel returns a 422 error) and SQL queries are parameterised to prevent SQL injection.
- Interactive documentation generated automatically at `/docs`.

| Endpoint | Returns |
| --- | --- |
| `GET /` | Status and date of the latest collection |
| `GET /stations/{id}/prix` | Current prices of a station (404 if unknown) |
| `GET /prix/moins-chers?carburant=gazole&region=...` | Cheapest stations in France or in a region |
| `GET /regions?carburant=gazole` | Median price per region and gap to the national median, in cents |

**Containerisation (Docker)**
- A `Dockerfile` (Python 3.12 slim) packages the pipeline, the dbt project and the API in one image.
- `docker-compose.yml` starts three services: PostgreSQL 16 (schema created automatically on first start, health check), the API, and the pipeline (run on demand).
- The whole project runs with three commands, without installing Python or PostgreSQL locally.

**Tests and continuous integration**
- 19 automated tests with pytest (`tests/`): reshaping, removal of out-of-range prices and duplicates, behaviour when the API returns nothing, Paris time zone, Parquet schema and paths, listing, counting, grouping and merging Parquet files for BigQuery, API parameter validation.
- A second CI job starts a temporary PostgreSQL database, loads a small test dataset and runs `dbt build` (models and data tests).
- GitHub Actions runs the tests on every push and pull request to `main` (`.github/workflows/tests.yml`); the badge at the top shows the latest result.

**Automated daily collection, BigQuery load and dbt (GitHub Actions)** (`.github/workflows/collecte.yml`)
- Runs every day at 07:23 UTC (08:23 in Paris in winter, 09:23 in summer), and on demand (`workflow_dispatch`), so the history no longer depends on a computer being switched on.
- Each collection is committed as a Parquet file to the orphan branch `donnees`, in `donnees/YYYY/MM/`. The code branch stays light, and the data branch is a first step towards a cloud version of the pipeline (BigQuery).
- The workflow fails visibly if the API returns nothing or no Parquet file is produced. Before writing, it checks the `donnees` branch with `git ls-remote`: if that command fails, the workflow fails; it only creates the branch when `ls-remote` succeeds and confirms that the branch does not exist.
- A second job, `chargement_bigquery`, runs after a successful collection and reloads the whole history into the BigQuery table `prix-carburants-517423.carburants.prix_brut` (EU region, free sandbox, no billing) with `src/charger_bigquery.py`:
  1. all Parquet files of the `donnees` branch are merged into one local file, so the history is sent in a single load job (several files in one job would require Cloud Storage, which requires billing);
  2. the file is loaded into a temporary table `prix_brut_nouveau`, and its row count is checked against the files. If the counts differ, the job stops and `prix_brut` is not touched;
  3. `prix_brut` is then deleted and recreated as a copy of the checked temporary table, its row count and new expiration date are checked, and the temporary table is deleted.
- Why recreate the table every day: in the sandbox, a table expires 60 days after it is created. A test showed that `WRITE_TRUNCATE` keeps the original expiration date, while recreating the table pushes it back by 60 days. The table is not partitioned by date, because sandbox partitions also expire after 60 days.
- Only load and copy jobs are used: no DML (not available in the sandbox) and no billing.
- The same job then runs `dbt build --target bigquery`: the staging views (dataset `staging`) and the mart tables (dataset `marts`) are rebuilt from `prix_brut`, and 23 of the 24 data tests run on them (the comparison with the API view only exists in PostgreSQL). A failing model or test fails the job. Rebuilding every day also pushes back the 60-day sandbox expiration of these views and tables, because dbt's `create or replace` resets it.
- `dbt source freshness --target bigquery` then checks that `prix_brut` is recent (warning after 26 hours, error after 50 hours). A stale table shows up as a failed step in the log but does not fail the job.
- The job only has read access to the repository. The credentials file created by `google-github-actions/auth` (`gha-creds-*.json`) is ignored by git, and a last step fails the job if any file in the working directory could be committed.

## Key findings

*Snapshot of 10 December 2026, after 61 collections since 12 October 2026.*

- **Validated against official figures:** during development, my national gazole median matched the officially published median, and the other fuels were within about 1 cent.
- **Prices have fallen since October:** the national gazole median went from about 2.40 € in mid-October to 1.99 € in December. Gazole stayed more expensive than SP98 until the end of November, which is unusual.
- **Bretagne is the cheapest region** for gazole (−3.8 cents below the national median of 1.987 €), followed by Pays de la Loire (−2.8 cents). **Corsica is the most expensive** (+7.4 cents), ahead of Île-de-France (+3.2 cents): 11.2 cents separate the cheapest and the most expensive region.
- **Prices cluster on round values**: in October, many stations in a region sold gazole at exactly 2.250 €, probably because stations of the same brand share a price.
- **Data freshness varies a lot by fuel:** 46 % of GPLc prices and 38 % of SP95 prices are more than 7 days old, against 16 % for gazole and SP95-E10. Fuels sold by fewer stations are updated less often.

## Data quality

![Data quality](images/page3-qualite.png)

| Issue found | How it was handled |
| --- | --- |
| Prices not updated for weeks | Excluded from analysis when older than 7 days, and measured per fuel |
| Out-of-range prices | Prices outside 0.50–4 € rejected at collection |
| GPS coordinates multiplied by 100,000 in the source | Divided by 100,000 in Power Query |
| About 400 stations with no price at all in the API | Not loaded: the collection keeps only station and fuel pairs that have a price |
| 4 stations with no region | Filtered out of regional views |
| Several collections on the same day (manual runs) | Detected with a "collections per day" chart; analysis uses the latest collection |
| Days with no collection (computer switched off) | Shown as gaps on a continuous date axis; a cloud scheduler would remove them |

## How to run

### With Docker (recommended)

Requirements: Docker Desktop.

1. Copy `.env.example` to `.env` and set your PostgreSQL password.
2. Start the database, run the pipeline, then start the API:

```bash
docker compose up -d db
docker compose run --rm pipeline     # collection, load, dbt build
docker compose up -d api             # then open http://localhost:8000/docs
```

The database is exposed on port 5433 of your machine, so it does not clash with a local PostgreSQL.

### Without Docker

Requirements: Python 3, PostgreSQL, Power BI Desktop (Windows).

```bash
python -m venv .venv
.venv\Scripts\Activate.ps1          # Windows PowerShell
pip install -r requirements.txt
```

1. Create a database `carburants` and run `sql/01_schema.sql` then `sql/02_vue_prix_actuels.sql`.
2. Copy `.env.example` to `.env` and set your PostgreSQL password.
3. Run the pipeline: `python src/pipeline.py`
4. (Optional) Schedule `src/pipeline.py` daily with Windows Task Scheduler.
5. Open `powerbi/carburants.pbip` (or the `carburants.pbix` copy) and refresh.
6. Start the API: `uvicorn api:app --reload --app-dir src`, then open http://127.0.0.1:8000/docs
7. Run the tests: `python -m pytest -v`
8. Build the dbt models and run the data tests: `cd dbt_carburants` then `dbt build` (check data freshness with `dbt source freshness`)

### Setting up the automated collection

Follow this order:

1. Push the commits to `main`.
2. Convert the existing CSV files to Parquet and publish them on the orphan branch `donnees` (PowerShell, from the project folder):

```powershell
python src/convertir_historique.py                 # data/raw/*.csv -> data/parquet/YYYY/MM/*.parquet
git ls-remote --exit-code --heads origin donnees   # exit code 2 expected: the branch does not exist yet
git worktree add --orphan -b donnees ..\fuel-donnees
New-Item -ItemType Directory -Force ..\fuel-donnees\donnees
Copy-Item -Recurse data\parquet\* ..\fuel-donnees\donnees\
git -C ..\fuel-donnees add donnees
git -C ..\fuel-donnees commit -m "ajout de l'historique des collectes"
git -C ..\fuel-donnees push -u origin donnees
git worktree remove ..\fuel-donnees
```

3. Only then, run the workflow once by hand: **Actions → Collecte quotidienne → Run workflow**. The schedule takes over on the following days.

For the BigQuery load:

1. In Google Cloud, give the service account the roles *BigQuery User* and *BigQuery Data Editor* on the project, and create a JSON key. Keep the key outside the repository (for example in `~/.gcp/`): key files are blocked by `.gitignore`.
2. In GitHub, add the content of the key as the repository secret `GCP_CLE_COMPTE_SERVICE` (**Settings → Secrets and variables → Actions**).
3. Test locally: `pip install -r requirements-cloud.txt`, then `python src/charger_bigquery.py data/parquet` (it uses the only `.json` file in `~/.gcp/`).
4. Run the workflow by hand with **Étapes à lancer: `chargement_seul`** to load BigQuery without a new collection. Afterwards the load runs every day after the collection.

## Repository structure

| Path | Content |
| --- | --- |
| `src/collecte.py` | API collection, reshaping, quality checks |
| `src/chargement.py` | Load into PostgreSQL |
| `src/pipeline.py` | Runs collection then load |
| `src/convertir_historique.py` | One-off conversion of the CSV history to Parquet |
| `src/charger_bigquery.py` | Daily BigQuery load through a checked temporary table |
| `src/essai_bigquery.py` | One-off BigQuery sandbox feasibility test |
| `requirements-cloud.txt` | Extra dependency for BigQuery |
| `src/api.py` | REST API (FastAPI) on current prices |
| `Dockerfile`, `docker-compose.yml` | Container image and services (database, API, pipeline) |
| `dbt_carburants/` | dbt project: staging and mart models, data tests |
| `tests/` | Automated tests (pytest) |
| `.github/workflows/tests.yml` | Continuous integration (GitHub Actions) |
| `.github/workflows/collecte.yml` | Daily collection to the `donnees` branch, then BigQuery load (GitHub Actions) |
| `sql/` | Schema, current-price view, analysis queries |
| `notebooks/` | API exploration |
| `powerbi/carburants.pbip`, `powerbi/carburants.Report/`, `powerbi/carburants.SemanticModel/` | Power BI dashboard as a Power BI Project (report and model as text files) |
| `powerbi/carburants.pbix` | Same dashboard as a single file |
| `images/` | Dashboard screenshots |

## Limitations and next steps

- The history starts on 12 October 2026: two months are enough to see a trend, not seasonal effects. The daily collection keeps building it.
- The daily collection, the BigQuery load and dbt on BigQuery now run in GitHub Actions, but the PostgreSQL load, dbt on PostgreSQL and Power BI still run locally from the CSV files. The BigQuery table is reloaded in full every day: fine for a few million rows, to be revisited if the history grows a lot. GitHub may delay scheduled runs, and disables them after 60 days without activity on a public repository.
- In PostgreSQL, price update times are still read as UTC, so they are 1 to 2 hours off; the Parquet files are correct.
- Stations with no price at all are not stored, so their number is not tracked over time.
- Next steps: a cloud version of the pipeline (BigQuery, dbt, Looker Studio), orchestration with Airflow, a quality log table filled at each collection (stations received, stations with no price, rejected prices, dbt test results), a comparison by brand, and deploying the API online.

## Data source

[Prix des carburants en France, flux instantané v2](https://data.economie.gouv.fr/explore/dataset/prix-des-carburants-en-france-flux-instantane-v2/), Ministère de l'Économie, Licence Ouverte.

---

**Furkan Mutlu** - [github.com/Furkan-Mtl](https://github.com/Furkan-Mtl)
