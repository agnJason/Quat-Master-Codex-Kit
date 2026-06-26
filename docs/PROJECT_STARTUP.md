# Project Startup

## Prerequisites

- Python 3.10+
- Node.js compatible with Next 16
- npm
- Network access if you want public data/bootstrap/news/quote refreshes

Python 3.10+ is required because the ORM models use modern union type
annotations that are evaluated during SQLAlchemy table registration.

Optional for public data bootstrap:

```bash
backend/venv/bin/pip install akshare
```

## 1. Configure Backend Env

```bash
cp project/backend/.env.example project/backend/.env
```

Fill only what you need:

- `CHAT_API_KEY`: required only for `/api/chat/completions`.
- `CHAT_BASE_URL`: optional OpenAI-compatible endpoint.
- `CHAT_MODEL`: default chat model.
- `DATABASE_URL`: optional. If omitted, backend uses
  `project/backend/data/quat_master.db`.
- `EXISTING_DATA_PATH`: optional path to an external source database.

Important: do not leave `DATABASE_URL=` or `EXISTING_DATA_PATH=` as empty active
assignments. Leave them commented unless you have real values.

## 2. Configure Frontend Env

```bash
cp project/frontend/.env.example project/frontend/.env.local
```

## 3. Install Backend

```bash
cd project
python3 -m venv backend/venv
backend/venv/bin/pip install -r backend/requirements.txt
mkdir -p backend/data
```

Initialize data with one of the flows in `docs/DATA_INIT.md` before expecting
market, strategy, chat-enrichment, or paper-trading pages to contain useful
records.

For a quick public-source smoke dataset:

```bash
backend/venv/bin/pip install akshare
PYTHONPATH=backend backend/venv/bin/python -m scripts.bootstrap_public_data --limit 300 --daily-days 120 --news-pages 1
```

## 4. Start Backend

```bash
cd project
PYTHONPATH=backend backend/venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Check:

```bash
curl http://127.0.0.1:8000/api/health
curl http://127.0.0.1:8000/api/data/status
curl http://127.0.0.1:8000/api/market/hotspots
```

## 5. Install And Start Frontend

```bash
cd project/frontend
npm install
npm run dev
```

Open:

```text
http://localhost:3000
```

## Docker Compose

After data initialization, Docker Compose can build both services:

```bash
cd project
docker compose up --build
```

Compose mounts `./data` into the backend container at `/app/data`. Put or create
`quat_master.db` there if you want Docker to use a host-mounted database:

```bash
mkdir -p project/data
cp /path/to/quat_master.db project/data/quat_master.db
```

## Key Pages

- `/market`: market overview.
- `/stocks`: stock list and search.
- `/stocks/[code]`: individual stock page.
- `/strategy`: ChiNext and Beta Value strategy candidates.
- `/watch`: realtime watch and intraday T-alerts.
- `/paper`: paper-trading accounts.
- `/hotspots`: local hotspot/news analysis.
- `/chat`: AI stock chat.
- `/ema-t`: EMA-T paper/live-admission workflow.

## Known Caveats

- This package does not include market data. Empty pages usually mean data has
  not been imported yet.
- Public data sources can change or rate-limit requests.
- `npm run lint` may show pre-existing issues in chat/hotspots pages.
- The scheduler starts with the FastAPI app. Use `/api/scheduler/status` to
  inspect jobs.
- Realtime quotes depend on external quote endpoints and may fail without
  network access.
- Chat requires a compatible `CHAT_API_KEY`; the rest of the system can run
  without it.
