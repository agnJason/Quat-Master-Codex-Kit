# Quat Master

Quat Master is a local-first A-share quant research and paper-trading platform
with a FastAPI backend and a Next.js frontend.

This repository is a sanitized migration package. It intentionally includes
source code, startup documentation, API references, and operating notes only.
It does not include market databases, chat exports, local Codex state, private
environment files, API keys, cookies, or git history.

> This project is for research, backtesting, paper trading, and AI-assisted
> market analysis. It is not investment advice. A-share trading has T+1,
> limit-up/limit-down, slippage, liquidity, and data-latency constraints.

## What Is Included

- `project/`: copied application source.
- `docs/PROJECT_STARTUP.md`: backend and frontend startup guide.
- `docs/DATA_INIT.md`: data initialization and refresh guide.
- `docs/API_AND_SKILLS_GUIDE.md`: backend API groups and Codex operating notes.
- `docs/api_routes.tsv`: generated FastAPI route inventory.
- GitHub housekeeping files: `.gitignore`, `.gitattributes`,
  `CONTRIBUTING.md`, `SECURITY.md`, `START_HERE.md`, `MANIFEST.md`.

## What Is Not Included

- No SQLite market database.
- No compressed data snapshot.
- No chat history or raw Codex thread export.
- No `.env`, `.env.local`, API key, bearer token, cookie, or local credential.
- No `.git`, `.codex`, `.agents`, `.claude`, `node_modules`, `.next`, or
  Python virtual environment.

Data should be fetched or imported by the user in the target environment. See
[docs/DATA_INIT.md](docs/DATA_INIT.md).

## Repository Layout

```text
.
├── README.md
├── START_HERE.md
├── MANIFEST.md
├── CONTRIBUTING.md
├── SECURITY.md
├── docs/
│   ├── API_AND_SKILLS_GUIDE.md
│   ├── DATA_INIT.md
│   ├── PROJECT_STARTUP.md
│   └── api_routes.tsv
└── project/
    ├── backend/
    ├── frontend/
    ├── docker-compose.yml
    └── start.sh
```

## Quick Start

Prerequisites: Python 3.10+, Node.js compatible with Next 16, npm, and network
access for public data/news refreshes.

Configure backend env:

```bash
cp project/backend/.env.example project/backend/.env
```

Configure frontend env:

```bash
cp project/frontend/.env.example project/frontend/.env.local
```

Install backend dependencies:

```bash
cd project
python3 -m venv backend/venv
backend/venv/bin/pip install -r backend/requirements.txt
mkdir -p backend/data
```

Before expecting market pages or strategy pages to be populated, initialize data
with one of the paths in [docs/DATA_INIT.md](docs/DATA_INIT.md). For a public
data smoke bootstrap:

```bash
backend/venv/bin/pip install akshare
PYTHONPATH=backend backend/venv/bin/python -m scripts.bootstrap_public_data --limit 300 --daily-days 120 --news-pages 1
```

Start backend:

```bash
cd project
PYTHONPATH=backend backend/venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Start frontend in another terminal:

```bash
cd project/frontend
npm install
npm run dev
```

Open:

```text
http://localhost:3000
```

Health checks:

```bash
curl http://127.0.0.1:8000/api/health
curl http://127.0.0.1:8000/api/data/status
```

## Main Features

### Market And Stocks

- Market overview, indices, stock list, stock detail pages.
- Daily K-line, intraday data, realtime quotes, hotspots, and news analysis.

### Strategy

- Beta Value after-close layout candidates.
- ChiNext Beater candidates and intraday preview.
- Win-rate/backtest exploration scripts.
- Market breadth and sector performance endpoints.

### Realtime Watch

- Watchlist.
- Intraday T-alerts based on minute-line average/VWAP, not daily K-line moving
  averages.
- Buy/sell reminder logic around deviation from intraday average and mean
  reversion.

### Paper Trading

- Multiple paper accounts.
- Buy/sell, deposits, snapshots, strategy run, and backfill.
- T+1 related behavior in paper executor logic.

### AI Chat

- OpenAI-compatible `/api/chat/completions` endpoint.
- Local data enrichment where available.
- Requires user-provided `CHAT_API_KEY` for live model calls.

### EMA-T

- EMA-T paper/live-admission workflow.
- Quote provider and broker bridge status.
- Managed account live scan, optimization, and go-live diagnostics.

## Pages

After frontend startup:

- `http://localhost:3000/market`
- `http://localhost:3000/stocks`
- `http://localhost:3000/strategy`
- `http://localhost:3000/watch`
- `http://localhost:3000/paper`
- `http://localhost:3000/hotspots`
- `http://localhost:3000/chat`
- `http://localhost:3000/ema-t`

## API

Full route list:

[docs/api_routes.tsv](docs/api_routes.tsv)

Core route groups:

- `/api/market/*`
- `/api/strategy/*`
- `/api/data/*`
- `/api/backtest/*`
- `/api/signals/*`
- `/api/paper/*`
- `/api/chat/*`
- `/api/ema-t/*`

See [docs/API_AND_SKILLS_GUIDE.md](docs/API_AND_SKILLS_GUIDE.md).

## Build Options

Local development is the recommended first path:

```bash
cd project
PYTHONPATH=backend backend/venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
cd frontend
npm install
npm run dev
```

Docker Compose is also available after user-side data initialization:

```bash
cd project
docker compose up --build
```

## Scheduler

FastAPI starts a background scheduler. Important local jobs include:

- 09:25 auction scan and paper-account strategy execution.
- 14:30 ChiNext intraday preview.
- 15:35 daily K-line update.
- 15:40 paper NAV snapshots.
- 15:45 valuation and north-flow collection.
- 15:50 ChiNext research/candidates refresh.
- 16:05 Beta Value after-close recommendations.

Inspect scheduler state:

```bash
curl http://127.0.0.1:8000/api/scheduler/status
```

## Acknowledgements

This migration package is source-only and does not vendor external repositories
or private skill data. During the project exploration and design process, the
following projects or workflows were used as references for ideas, architecture,
or product direction:

Open-source project references:

- [microsoft/qlib](https://github.com/microsoft/qlib): AI-oriented quant
  research platform structure.
- [mementum/backtrader](https://github.com/mementum/backtrader): event-driven
  backtesting and broker-like accounting ideas.
- [ricequant/rqalpha](https://github.com/ricequant/rqalpha): replaceable
  algorithmic backtest framework patterns.
- [akfamily/akshare](https://github.com/akfamily/akshare): public financial data
  interface and data-bootstrap inspiration.
- [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents):
  multi-agent market research, debate, and decision workflow.
- [Fincept-Corporation/FinceptTerminal](https://github.com/Fincept-Corporation/FinceptTerminal):
  financial terminal-style interface and data exploration patterns.
- [ZhuLinsen/daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis):
  daily stock-analysis workflow, especially hotspot and news-analysis surfaces.
- [Vibe_trading](https://github.com/search?q=Vibe_trading&type=repositories):
  conversational AI-assisted trading research flow. Canonical URL not confirmed.
- [QuantDinger](https://github.com/search?q=QuantDinger&type=repositories):
  quant research and strategy-workflow reference. Canonical URL not confirmed.
- [last30Days-skill](https://github.com/search?q=last30Days-skill&type=repositories):
  recent-window analysis and skill packaging reference. Canonical URL not
  confirmed.

Market-analysis skills and methods used during research:

- [serenity-alpha](docs/ACKNOWLEDGEMENTS.md#serenity-alpha)
- [serenity-chokepoint-investing](docs/ACKNOWLEDGEMENTS.md#serenity-chokepoint-investing)
- [gf-dma-health-index](docs/ACKNOWLEDGEMENTS.md#gf-dma-health-index)
- [tam-adj-peg](docs/ACKNOWLEDGEMENTS.md#tam-adj-peg)
- [bayesian-intrinsic-growth-valuation](docs/ACKNOWLEDGEMENTS.md#bayesian-intrinsic-growth-valuation)
- [deep-research style source checking](docs/ACKNOWLEDGEMENTS.md#codex-research-and-qa-workflows)

More detail is in [docs/ACKNOWLEDGEMENTS.md](docs/ACKNOWLEDGEMENTS.md). If this
repository is published publicly, review each referenced upstream project's
license and replace search links with exact upstream URLs when confirmed.

## For A New Codex

Read these first:

1. [START_HERE.md](START_HERE.md)
2. [docs/PROJECT_STARTUP.md](docs/PROJECT_STARTUP.md)
3. [docs/DATA_INIT.md](docs/DATA_INIT.md)
4. [docs/API_AND_SKILLS_GUIDE.md](docs/API_AND_SKILLS_GUIDE.md)

When answering stock questions, refresh or verify live market/news data first.
Do not infer current recommendations from stale local data.
