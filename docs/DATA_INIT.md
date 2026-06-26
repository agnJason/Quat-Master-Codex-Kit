# Data Initialization

This migration package does not include a SQLite database or compressed market
data snapshot. Each user should fetch, import, or attach data in their own
environment.

The default backend database path is:

```text
project/backend/data/quat_master.db
```

Do not set `DATABASE_URL` to an empty value. If `DATABASE_URL` is omitted, the
backend uses the default path above.

## Reproduction Levels

### Level 0: Build And Empty Startup

This verifies that the app starts, but most pages will be empty:

```bash
cd project
python3 -m venv backend/venv
backend/venv/bin/pip install -r backend/requirements.txt
mkdir -p backend/data
PYTHONPATH=backend backend/venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Expected status before data import:

```bash
curl http://127.0.0.1:8000/api/data/status
```

The response should show `no_database` or table counts near zero.

### Level 1: Public-Source Smoke Bootstrap

Use this when the new user has no existing database and wants a small,
reproducible dataset. It fetches a stock universe with `akshare`, creates core
tables, builds a rule-based sector map, downloads Tencent daily K-lines, updates
major indices, and optionally crawls recent news.

Install optional bootstrap dependency:

```bash
cd project
backend/venv/bin/pip install akshare
```

Run a small bootstrap:

```bash
PYTHONPATH=backend backend/venv/bin/python -m scripts.bootstrap_public_data --limit 300 --daily-days 120 --news-pages 1
```

Useful variants:

```bash
# Full stock universe, slower.
PYTHONPATH=backend backend/venv/bin/python -m scripts.bootstrap_public_data --limit 0 --daily-days 260 --news-pages 3

# Only stock list, classification, and sector map.
PYTHONPATH=backend backend/venv/bin/python -m scripts.bootstrap_public_data --limit 0 --skip-daily
```

The smoke bootstrap is enough to test:

- `/api/market/stocks`
- `/api/market/kline/{code}`
- `/api/market/indices`
- `/api/market/hotspots`
- `/api/market/hotspots/{topic}`
- `/api/data/status`

### Level 2: Use An Existing Compatible Database

If you already have a compatible `quat_master.db`, place it here:

```bash
mkdir -p project/backend/data
cp /path/to/your/quat_master.db project/backend/data/quat_master.db
```

Or set an absolute `DATABASE_URL` in `project/backend/.env`:

```bash
DATABASE_URL=sqlite:////absolute/path/to/quat_master.db
```

### Level 3: Import From An Existing A-Stock Database

Some import scripts read from `EXISTING_DATA_PATH`. Configure it only when you
actually have that source database:

```bash
EXISTING_DATA_PATH=/absolute/path/to/astock.db
```

Then run:

```bash
cd project
PYTHONPATH=backend backend/venv/bin/python -m scripts.import_data
```

After this, continue with the refresh commands below.

## Refresh Commands

Daily bars and indices:

```bash
PYTHONPATH=backend backend/venv/bin/python -m scripts.update_daily
curl -X POST http://127.0.0.1:8000/api/market/update-now
```

News, forum posts, and research reports:

```bash
PYTHONPATH=backend backend/venv/bin/python -m scripts.crawl_sentiment --mode news --pages 3
PYTHONPATH=backend backend/venv/bin/python -m scripts.crawl_sentiment --mode forum --stocks 600519,000858 --pages 1
PYTHONPATH=backend backend/venv/bin/python -m scripts.crawl_sentiment --mode report --pages 2
PYTHONPATH=backend backend/venv/bin/python -m scripts.crawl_sentiment --mode stats
```

Strategy outputs:

```bash
PYTHONPATH=backend backend/venv/bin/python -m scripts.generate_beta_value_recommendations
PYTHONPATH=backend backend/venv/bin/python -m scripts.simulate_chinext_beater
PYTHONPATH=backend backend/venv/bin/python -m scripts.simulate_high_low_tracker
```

## News And Hotspot Dependencies

The hotspot API is local-model based:

- `daily_bars`: price and volume history.
- `stock_sectors`: sector/theme membership.
- `stocks`: names and active flags.
- `news_articles`: optional news route enrichment.

`scripts.bootstrap_public_data` creates `stock_sectors` from rule-based
classification. If you import your own database, make sure it includes
`stock_sectors`; otherwise `/api/market/hotspots` will be empty or fail.

News endpoints and AI-chat news enrichment read from `news_articles`.
Run `scripts.crawl_sentiment --mode news` to populate it.

## External Interface Notes

Public data sources can change without notice:

- stock universe: `akshare`
- daily K-line, realtime, intraday, valuation: Tencent Finance endpoints
- north-flow and money-flow: EastMoney endpoints
- news/forum/research crawlers: EastMoney, Sina, iFeng, THS, Xueqiu crawler code

If a source fails, retry conservatively, check the crawler log, and verify table
counts instead of assuming the local data is current.

## Useful Checks

After backend startup:

```bash
curl http://127.0.0.1:8000/api/data/status
curl 'http://127.0.0.1:8000/api/market/stocks?active_only=true'
curl http://127.0.0.1:8000/api/market/indices
curl http://127.0.0.1:8000/api/market/hotspots
curl http://127.0.0.1:8000/api/strategy/beta-value
```

If the database is empty or missing tables, these endpoints may return empty
lists or errors until the import/refresh path has completed.

## Minimum Tables To Expect

The active application commonly reads:

- `stocks`
- `daily_bars`
- `index_daily`
- `stock_sectors`
- `stock_classification`
- `news_articles`
- `forum_posts`
- `research_reports`
- `north_flow`
- `daily_basic`
- paper-trading tables
- strategy candidate/history tables
- EMA-T state/order/scan tables

Exact table requirements vary by page and API route. Use backend logs and
`docs/api_routes.tsv` to narrow missing-data issues.
