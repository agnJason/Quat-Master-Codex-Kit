# API And Skill Guide

The complete generated route table is:

`docs/api_routes.tsv`

## Backend API Groups

### Market

Prefix: `/api/market`

Main routes:

- `GET /api/market/stocks`
- `GET /api/market/kline/{code}`
- `GET /api/market/index/{code}`
- `GET /api/market/north-flow`
- `GET /api/market/overview`
- `GET /api/market/indices`
- `GET /api/market/intraday/{code}`
- `GET /api/market/realtime`
- `GET /api/market/hotspots`
- `GET /api/market/hotspots/{topic}`
- `POST /api/market/update-now`

Primary data sources:

- local SQLite `daily_bars`, `index_daily`, `stock_classification`, `news_articles`;
- Tencent realtime/minute quote endpoints;
- EastMoney/news crawler code for hotspot/news refresh.

Hotspots use a local sector model, not a remote hotspot API. Required tables are
`daily_bars`, `stock_sectors`, and `stocks`; `news_articles` only enriches the
topic detail route/timeline.

### Strategy

Prefix: `/api/strategy`

Main routes:

- `GET /api/strategy/factor-ranking`
- `GET /api/strategy/backtest-summary`
- `GET /api/strategy/chinext-beater`
- `POST /api/strategy/chinext-beater/refresh`
- `GET /api/strategy/chinext-beater/intraday-preview`
- `POST /api/strategy/chinext-beater/intraday-preview`
- `GET /api/strategy/beta-value`
- `POST /api/strategy/beta-value/refresh`
- `GET /api/strategy/market-breadth`
- `GET /api/strategy/sector-performance`

Important scripts:

- `backend/scripts/generate_beta_value_recommendations.py`
- `backend/scripts/simulate_chinext_beater.py`
- `backend/scripts/backtest_win_rate_variants.py`
- `backend/scripts/explore_win_rate_filters.py`

### Data Status

Prefix: `/api/data`

- `GET /api/data/status`
- `GET /api/data/stock/{code}`

### Backtest And Signals

Prefixes: `/api/backtest`, `/api/signals`

Used for strategy summaries, NAV curve, live scans, scheduler status, and manual
scan triggers.

### Paper Trading

Prefix: `/api/paper`

Supports accounts, deposits, buy/sell, snapshots, strategy run, backfill, and
account settings. A-share T+1 behavior is encoded in the paper executor logic.

### Chat

Prefix: `/api/chat`

- `POST /api/chat/completions`

Requires `CHAT_API_KEY` for live LLM calls. The chat backend enriches answers
with local data where possible.

### EMA-T

Prefix: `/api/ema-t`

Contains defaults, TradingView watchlist sync, quote provider/broker bridge
status, managed account live scans, backtests, optimization, and go-live
admission diagnostics.

## Scheduler Jobs

The backend scheduler is in:

`project/backend/app/core/scheduler.py`

Important daily jobs:

- 09:25 auction scan and paper-account strategy execution
- 14:30 ChiNext intraday preview
- 15:35 daily K-line update
- 15:40 paper NAV snapshots
- 15:45 valuation/north flow
- 15:50 ChiNext research/candidates
- 16:05 Beta Value after-close recommendations

## Codex Skill Guidance

For a new Codex working in this project:

- Use repo inspection first for code behavior.
- Use local SQLite and backend APIs before making broad market claims.
- For current financial/news questions, browse or query live sources; do not rely on stale local data only.
- Use `deep-research` style workflow for sector/news/industry impact analysis:
  check primary sources first, then credible financial media, then local market data.
- Use browser/frontend QA tools when changing UI.
- Do not copy real `.env` files, tokens, cookies, API keys, or local credentials.
- Do not treat `watchlist` strategy candidates as buy recommendations.
- Always separate:
  - confirmed data;
  - inference from data;
  - trade plan;
  - invalidation point.

## Useful Local Commands

```bash
# Bootstrap a small public-source dataset
backend/venv/bin/pip install akshare
PYTHONPATH=backend backend/venv/bin/python -m scripts.bootstrap_public_data --limit 300 --daily-days 120 --news-pages 1

# Backend API route export
PYTHONPATH=backend backend/venv/bin/python - <<'PY'
from app.main import app
for r in app.routes:
    path = getattr(r, "path", "")
    if path.startswith("/api"):
        print(sorted(getattr(r, "methods", []) or []), path, getattr(r, "name", ""))
PY

# Generate Beta Value recommendations
PYTHONPATH=backend backend/venv/bin/python -m scripts.generate_beta_value_recommendations

# Update daily bars
PYTHONPATH=backend backend/venv/bin/python -m scripts.update_daily

# Crawl news/forum/research data
PYTHONPATH=backend backend/venv/bin/python -m scripts.crawl_sentiment --mode news --pages 3
```
