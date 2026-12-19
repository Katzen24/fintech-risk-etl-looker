# fintech-risk-etl-looker

A reproducible ETL pipeline (Python + DuckDB) that takes about 13 million card transactions, cleans
and validates them, and turns them into small analytical tables ready for a Looker Studio dashboard. A
Streamlit app is included so the results can be reviewed locally without any cloud account.

There is no database server to install: the warehouse is a single local DuckDB file
(`data/warehouse/fintech_risk.duckdb`) created by the pipeline. `pip install` and one command are
enough to run it. Docker is optional.

**Dataset:** [Financial Transactions Dataset: Analytics](https://www.kaggle.com/datasets/computingvictor/transactions-fraud-datasets)
by computingvictor on Kaggle. Download it from that page (it is not included in this repository).

![Overview tab with the full Kaggle dataset](docs/img/01-overview.png)

## Why this project

A risk or product team usually wants answers to questions like these without opening a 1.2 GB CSV:

- How much is processed per day and per channel (chip, swipe, online), and what is the average ticket?
- What is the labeled fraud rate, and which segments concentrate it?
- Which merchant categories (MCC) drive most of the volume? Is the business dependent on a few of them?
- Which transactions have amounts that are unusual for their category?
- Did the last load run correctly? How many rows were rejected, and why?

The pipeline answers them with tables that are cheap to query, documented, and checked on every run.

## Results on the full dataset

These numbers come from a single run over the complete Kaggle files (13,305,915 transactions,
January 2010 to October 2019). The run took about 3.5 minutes end to end on a 4-core machine with
15 GB of RAM, and every quality check passed.

| Metric | Value |
|---|---|
| Transactions loaded | 13,305,915 (0 rejected, 0 duplicates) |
| Gross purchase volume | $639.4M (net of refunds: $571.8M) |
| Average / median ticket | $50.56 / $31.87 |
| Refund rate | 4.96% of transactions |
| Fraud label coverage | 67% (8,914,963 labeled transactions) |
| Fraud rate (over labeled) | 0.15% (13,332 cases) |
| Amount outliers | 2.97% by IQR, 1.03% by Z-score |
| MCC concentration | HHI 401, top 10 MCCs hold 56.5% of volume |

What stood out:

- **Online is where the fraud is.** Online transactions are 11.7% of the volume but carry about 66% of
  the labeled fraud. Their fraud rate is 0.84%, against 0.10% for chip and 0.03% for swipe.
- **Authorization errors are a strong signal.** Transactions with a "Bad CVV" error have a 3.4% fraud
  rate, more than 20 times the baseline. "Bad Expiration" and "Bad Card Number" are around 1.1% to 1.3%.
- **The chip migration is visible in the data.** At the start of 2015, swipe volume drops sharply and
  chip volume takes its place, while online stays flat.
- **Volume is not concentrated by category.** An HHI of 401 is well below the usual 1,500 threshold.
  Money transfers and service stations are the two largest MCCs, at about 8% each.
- **Foreign merchants are rare but risky.** A few merchant locations outside the U.S. show fraud rates
  above 50%, but they have few transactions, so they are treated as leads to investigate, not as conclusions.

## Screenshots

All screenshots were taken from the Streamlit app after running the pipeline on the full dataset.

| Volume and ticket by channel | Fraud by segment |
|---|---|
| ![Volume](docs/img/02-volume.png) | ![Risk](docs/img/03-risk.png) |

| MCC concentration | Amount outliers |
|---|---|
| ![MCC](docs/img/04-mcc-concentration.png) | ![Anomalies](docs/img/05-anomalies.png) |

Data quality checks for the run:

![Quality checks](docs/img/06-data-quality.png)

Structured logs from the same run (`logger` and `run_id` fields trimmed to fit the image):

![Pipeline run](docs/img/07-pipeline-run.png)

<details>
<summary>Tests (50 passing)</summary>

![pytest](docs/img/08-tests.png)

</details>

## Architecture

```mermaid
flowchart LR
    A[Kaggle zip / folder / kagglehub / sample] --> B[extract.py<br/>chunked reads]
    B --> C[transform.py<br/>types, rules, dedup]
    C --> D[(DuckDB file<br/>raw)]
    C --> R[(raw.transactions_rejected)]
    D --> E[core<br/>dimensions and fact view]
    E --> F[marts<br/>tables rebuilt each run]
    F --> G[quality_checks.py<br/>audit tables]
    F --> H[export.py]
    H --> I[CSV in ./exports]
    H --> J[BigQuery, optional]
    I --> K[Looker Studio]
    J --> K
    F --> L[Streamlit on :8501]
```

Everything to the left of Looker Studio runs locally (with plain Python or, optionally, Docker).
Looker Studio is a Google web service; this project prepares the data so it can connect to it.

### Database layers

All layers live as schemas inside the same DuckDB file.

| Schema | Contents | Stored as |
|---|---|---|
| `raw` | Transactions, cards, clients, MCC codes and fraud labels, typed and deduplicated. Invalid rows go to `raw.transactions_rejected` with the reason and the original record as JSON. | Tables |
| `core` | `dim_card`, `dim_client`, `dim_mcc`, `dim_date`, `fact_transactions` and `amount_profile` (outlier bounds per MCC). | Views and one table |
| `marts` | `kpi_overview`, `daily_volume`, `monthly_volume`, `mcc_concentration`, `fraud_by_segment`, `state_risk`, `error_breakdown`, `top_outliers`, `run_audit`, `quality_latest`. | Tables rebuilt each run (the last two are views) |
| `audit` | `pipeline_runs` (one row per run with counts, parameters and step timings) and `quality_checks`. | Tables |

### Repository layout

```
.
├── requirements.txt
├── .env.example
├── docker-compose.yml         optional, runs the same thing in containers
├── Dockerfile
├── sql/
│   ├── 01_schema.sql          raw, core and audit schemas, dimension views
│   └── 02_marts.sql           analytical marts, rebuilt on every run
├── src/
│   ├── config.py              environment variables and validation
│   ├── extract.py             reads from zip, folder, kagglehub or the sample
│   ├── transform.py           cleaning, validation rules, IQR and Z-score outliers
│   ├── load.py                bulk inserts into DuckDB, idempotent reloads
│   ├── quality_checks.py      quality checks and reconciliations
│   ├── export.py              CSV and BigQuery export
│   ├── logging_setup.py       JSON logs
│   └── pipeline.py            orchestration (entry point)
├── dashboard/                 Streamlit app with custom HTML and CSS
├── tests/                     pytest unit tests and an end-to-end run on the sample
├── scripts/make_sample_data.py
├── docs/img/                  screenshots used in this README
└── data/
    ├── sample/                small synthetic sample with the same format as the dataset
    ├── raw/                   optional place for the Kaggle zip (git-ignored)
    └── warehouse/             the DuckDB file created by the pipeline (git-ignored)
```

## Running it

You only need Python 3.11+. No database server, no Docker.

### 1. Install

```bash
git clone https://github.com/Katzen24/fintech-risk-etl-looker.git
cd fintech-risk-etl-looker
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

A `.env` file is optional. Copy `.env.example` to `.env` only if you want to change a setting
(on Windows PowerShell: `Copy-Item .env.example .env`).

### 2. Quick test with the bundled sample

With `DATA_SOURCE=fixture` (the default) the pipeline uses `data/sample/`, a synthetic sample of 6,000
transactions in the same format as the real files. It deliberately includes duplicates, empty amounts,
invalid dates and extreme values so the quality rules have something to catch.

```bash
python -m src.pipeline
python -m streamlit run dashboard/app.py
```

The first command creates `data/warehouse/fintech_risk.duckdb`, builds the marts and writes the CSV
files to `exports/`. The second opens the dashboard at <http://localhost:8501>.

### 3. With the full Kaggle dataset

Download the zip from the [Kaggle page](https://www.kaggle.com/datasets/computingvictor/transactions-fraud-datasets).
There is no need to unzip it: the pipeline reads the files straight from the archive, even if they are
inside a subfolder.

**Option A, move the zip into the project.** Copy it to `data/raw/` and set in `.env`:

```dotenv
DATA_SOURCE=zip
DATA_ZIP_FILE=your-file-name.zip
```

**Option B, leave it where it is.** Point `DATA_HOST_DIR` to the folder that contains it:

```dotenv
DATA_SOURCE=zip
DATA_HOST_DIR=C:/Users/<your-user>/Downloads
DATA_ZIP_FILE=your-file-name.zip
```

On macOS or Linux it would look like `DATA_HOST_DIR=/Users/<your-user>/Downloads`. If the folder
contains exactly one `.zip`, `DATA_ZIP_FILE` can stay empty.

Then run `python -m src.pipeline` again.

Other sources: `DATA_SOURCE=kagglehub` downloads the dataset automatically (fill in
`KAGGLE_USERNAME` and `KAGGLE_KEY` from *Kaggle → Settings → API → Create New Token*), and
`DATA_SOURCE=directory` reads already-extracted CSV files from `DATA_HOST_DIR`. To iterate faster,
limit the load with `MAX_ROWS=500000`.

### Useful commands

| What | Command |
|---|---|
| Run the ETL | `python -m src.pipeline` |
| Open the dashboard | `python -m streamlit run dashboard/app.py` |
| Run the tests and the linter | `pip install -r requirements-dev.txt`, then `pytest` and `ruff check .` |
| Query the warehouse with SQL | `python -c "import duckdb; print(duckdb.connect('data/warehouse/fintech_risk.duckdb', read_only=True).sql('SELECT * FROM marts.kpi_overview'))"` |
| Start over | delete `data/warehouse/fintech_risk.duckdb` |

### Optional: Docker

The same pipeline can run in containers. `docker compose up --build` runs the ETL once and, if it
succeeds, starts the dashboard at <http://localhost:8501>. The DuckDB file and the CSV files are written
to the same `data/warehouse/` and `exports/` folders on your machine. `docker compose run --rm etl`
reruns only the ETL, and `docker compose --profile test run --rm tests` runs the tests.

## What each stage does

**Extract.** Transactions are read in chunks (`CHUNK_SIZE`, 250,000 rows by default) so the 1.2 GB CSV
never sits in memory at once. Fraud labels come as a ~160 MB JSON file and are streamed with `ijson`.

**Transform.** Every chunk goes through the same rules:

- Amounts stored as text (`$-77.00`, `$1,234.50`) become numbers; negative amounts are flagged as refunds.
- The channel is normalized to `chip`, `swipe` or `online`. Online purchases have no merchant state, so
  it is stored as null and shown as `ONLINE` in the fact view.
- ZIP codes lose the `.0` suffix and keep their leading zeros.
- Authorization errors are counted (the field can hold several, comma-separated).
- Rows are rejected with an explicit reason: missing id, date, card or client, empty or non-numeric
  amount, amount or date out of range, or unknown channel.
- Deduplication by `transaction_id`, within each chunk and across chunks (`INSERT OR IGNORE` on the primary key).

`card_number`, `cvv` and `address` are dropped from cards and clients. The data is synthetic, but these
fields add nothing to the analysis and it is a good habit not to move sensitive fields around.

**Outliers.** Computed per MCC and only over positive purchases, because comparing a toll payment
with an electronics purchase says nothing. Two criteria are used:

- IQR: flagged when the amount is above `Q3 + k·IQR` or below `Q1 − k·IQR` (`OUTLIER_IQR_K`, default 1.5).
- Z-score: flagged when `|amount − mean| / std` is above `OUTLIER_Z_THRESHOLD` (default 3).

Python computes the bounds over all loaded rows and stores them in `core.amount_profile`; the
`core.fact_transactions` view applies the comparison. A blocking quality check makes sure the outlier
count computed in Python matches the one in the database exactly.

**Quality checks.** Stored in `audit.quality_checks` and shown in the *Data quality* tab. Checks with
`error` severity end the run as `failed_quality` with exit code 1 (configurable with
`QUALITY_FAIL_ON_ERROR`).

| Check | Severity |
|---|---|
| At least one transaction loaded | error |
| Reject rate ≤ `QUALITY_MAX_REJECT_RATE` | error |
| Reconciliation: `daily_volume` and `kpi_overview` totals = rows loaded | error |
| Outlier reconciliation, Python vs. SQL | error |
| Duplicate rate ≤ `QUALITY_MAX_DUPLICATE_RATE` | warning |
| Null rate in key columns | warning |
| Fraud label coverage ≥ `QUALITY_MIN_LABEL_COVERAGE` | warning |
| Cards, clients or MCCs missing from their catalogs | warning |

**Logs.** Everything goes to stdout as JSON, one line per event, tagged with the run's `run_id`.
When running with Docker, the log files are rotated (10 MB, three files per service).

## Connecting Looker Studio

At the end of each run the pipeline writes one CSV per mart to `./exports/`, plus a `manifest.json`
with the `run_id` and row counts. There are three ways to get them into Looker Studio, from simplest to
most automated:

1. **Upload the CSV files.** In Looker Studio: *Create → Data source → File Upload*, then upload, for
   example, `daily_volume.csv` and `mcc_concentration.csv`. Good for a demo; every refresh means
   uploading the file again.
2. **Google Sheets.** Import the CSV files into a sheet (*File → Import*, replacing the current sheet)
   and use the Google Sheets connector. The marts are small (the largest, `daily_volume`, has about
   11,000 rows on the full dataset), so they fit comfortably.
3. **BigQuery, recommended for frequent refreshes.** In `.env`:

   ```dotenv
   INSTALL_BIGQUERY=true
   EXPORT_TARGETS=csv,bigquery
   BQ_PROJECT_ID=your-project
   BQ_DATASET=fintech_risk_marts
   GOOGLE_APPLICATION_CREDENTIALS=/secrets/your-key.json
   ```

   Put a service account key with the *BigQuery Data Editor* and *BigQuery Job User* roles in
   `./secrets/` (git-ignored), install the client with `pip install -r requirements-bigquery.txt`
   (or rebuild with `docker compose build` if you use Docker), set `GOOGLE_APPLICATION_CREDENTIALS` to
   the key's path, and run the ETL. Each run replaces the tables. In Looker Studio, use the BigQuery
   connector.

Suggested report pages:

- **Overview**: scorecards from `kpi_overview` and a monthly series from `monthly_volume`.
- **Volume and ticket**: `daily_volume` with a date range control and a `channel` filter.
- **Risk**: `fraud_by_segment` and `state_risk`. Build the rate as a calculated field,
  `SUM(fraud_count) / SUM(labeled_count)`; averaging `fraud_rate` across rows gives the wrong number.
- **Concentration**: `mcc_concentration` as a table with `amount_share` and `cumulative_amount_share`.
- **Data quality**: `run_audit` and `quality_latest`.

## Design decisions and trade-offs

**DuckDB instead of a database server.** This is a batch analytics workload: one writer, large scans
and aggregations, no concurrent transactional users. DuckDB is an embedded columnar engine built for
exactly that. It runs in-process, stores everything in one file, needs no credentials or setup, and
supports the SQL the marts rely on (`FILTER`, window functions, quantiles, schemas). If the project
needed concurrent writers or a shared server, the SQL would port to PostgreSQL with small changes.

**Exporting marts instead of connecting Looker Studio to the database.** Looker Studio cannot read a
local file, and exposing a database to the internet means opening ports and storing credentials in
Google. Every chart would also query 13 million rows. Exporting pre-aggregated tables keeps the data
private, makes the dashboard fast, and turns the contract between engineering and BI into a small,
documented set of tables. The cost is that data only refreshes when the pipeline runs, which is fine
for this kind of analysis.

**Full reload instead of incremental loads.** Each run empties `raw` and loads everything again. For a
historical dataset that does not change, this is the simplest option and guarantees idempotency. If
daily files started arriving, the next step would be loading by date partition and rebuilding only the
affected days of the marts.

**Marts as tables rebuilt from SQL.** They are recreated at the end of each run from `02_marts.sql`, so
the business logic lives in versioned SQL and is not duplicated in Python. The fact table is a view, to
avoid keeping two copies of 13 million rows.

**Outlier bounds in Python, comparison in SQL.** The detection logic had to live in Python and be
covered by pytest. To avoid moving 13 million rows back and forth, Python only computes quantiles and
means per MCC (a couple of NumPy arrays in memory) and the database does the comparison. The
reconciliation between both sides is a blocking check.

**Streamlit in addition to Looker Studio.** The Streamlit app is for reviewing a run locally without a
Google account. It reads the marts from the DuckDB file and falls back to the exported CSV files if
the file is not available. It does not replace Looker Studio, which remains the intended tool for
business users.

**No orchestrator.** A single `python -m src.pipeline` with clearly separated steps is enough at this
size. Each step is already an isolated function, so moving to Airflow, Dagster or Prefect later would
not require rewriting the logic.

## Assumptions and dataset limitations

- The dataset is synthetic. It is useful for practicing the whole workflow, not for drawing conclusions
  about real-world fraud.
- Fraud labels (`train_fraud_labels.json`) cover about two thirds of the transactions. Every fraud rate
  uses labeled transactions as the denominator, not the total. Some months have no fraud cases at all
  among labeled transactions, which shows up as flat stretches at zero in the monthly chart.
- Amounts are assumed to be in U.S. dollars. Negative amounts are treated as refunds and excluded from
  the average ticket and from outlier detection.
- The `errors` field records authorization errors, but the dataset does not say whether the transaction
  was approved. Errors are reported as a signal, not as declines.
- Online purchases have no merchant state or ZIP code. Purchases abroad store the country name in the
  `merchant_state` field.
- MCCs with few transactions produce unstable outlier bounds. The dashboard hides segments with fewer
  than 30 labeled transactions when showing rates.
- The sample in `data/sample/` is synthetic and generated by `scripts/make_sample_data.py`. Its numbers
  do not represent the real dataset.

## Environment variables

All of them are listed in `.env.example`. The most relevant ones:

| Variable | Purpose | Default |
|---|---|---|
| `DUCKDB_PATH` | Location of the DuckDB file | `data/warehouse/fintech_risk.duckdb` |
| `DATA_SOURCE` | `fixture`, `zip`, `directory` or `kagglehub` | `fixture` |
| `DATA_HOST_DIR` | Folder that holds the zip or CSV files | `./data/raw` |
| `DATA_ZIP_FILE` | Zip file name inside that folder | empty |
| `CHUNK_SIZE` | Rows per chunk when reading transactions | `250000` |
| `MAX_ROWS` | Maximum transactions to load (0 = all) | `0` |
| `OUTLIER_IQR_K` / `OUTLIER_Z_THRESHOLD` | Outlier sensitivity | `1.5` / `3.0` |
| `MAX_ABS_AMOUNT` | Largest absolute amount accepted | `100000` |
| `QUALITY_*` | Quality check thresholds | see file |
| `EXPORT_TARGETS` | `csv`, `bigquery`, or both, comma-separated | `csv` |
| `DASHBOARD_PORT` | Dashboard port | `8501` |

## Troubleshooting

- **`Zip file not found at ...`**: check that `DATA_HOST_DIR` points to the folder (not
  the file) and that `DATA_ZIP_FILE` has the exact name, including the extension.
- **`Could not set lock on file ... fintech_risk.duckdb`**: DuckDB allows a single writer. Close any
  other program that has the file open (a SQL client or another pipeline run) and try again.
- **Permission errors writing to `exports/` or `data/warehouse/` with Docker on Linux**: the container
  runs as UID 1000. If your user has a different UID, run `sudo chown -R 1000:1000 exports data/warehouse`.
- **Port 8501 already in use**: start Streamlit with `--server.port 8502`, or change `DASHBOARD_PORT`
  when using Docker.
- **Running out of memory on the full dataset**: lower `CHUNK_SIZE` to 100000 (and, with Docker, make
  sure Docker Desktop has at least 4 GB of RAM).
