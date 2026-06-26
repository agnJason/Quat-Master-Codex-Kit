# Quat Master Start Here

This is a sanitized handoff package for moving `quat_master` into a new Codex
workspace or GitHub repository.

## Read Order

1. `README.md`
   Project overview, repository layout, quick start, pages, API groups, and
   safety notes.
2. `docs/PROJECT_STARTUP.md`
   Exact backend/frontend startup steps.
3. `docs/DATA_INIT.md`
   How to create or import market data in the new environment, including the
   public-source bootstrap path.
4. `docs/API_AND_SKILLS_GUIDE.md`
   Backend route groups, useful commands, and Codex operating guidance.
5. `docs/ACKNOWLEDGEMENTS.md`
   Referenced projects, market-analysis skills, and research workflows.
6. `docs/api_routes.tsv`
   Generated FastAPI route inventory.

## Included

- `project/`: application source code.
- `docs/`: startup, data, API, and operating guides.
- GitHub repository metadata and security documents.

## Excluded On Purpose

- Market databases and compressed data snapshots.
- Chat history and raw Codex event exports.
- `.git`, `.agents`, `.codex`, `.claude`.
- `frontend/node_modules`, `frontend/.next`.
- `backend/venv`, Python caches.
- Real env files: `backend/.env`, `frontend/.env.local`.
- SQLite WAL/SHM files, runtime logs, and temporary batch outputs.

No real API keys, bearer tokens, cookies, or local credentials are included.
