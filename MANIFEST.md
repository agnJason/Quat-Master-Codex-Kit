# Migration Manifest

Generated: 2026-06-26

## Package Shape

This package is intentionally source-only. It is designed to be small,
GitHub-ready, and safe to move into a new Codex workspace.

Major parts:

- `project/`: application source.
- `docs/`: startup, data, API, and operating documentation.
- Root repository files: `README.md`, `START_HERE.md`, `.gitignore`,
  `.gitattributes`, `CONTRIBUTING.md`, `SECURITY.md`.

## Included

- FastAPI backend source.
- Next.js frontend source.
- Generated API route table.
- Data initialization guide for user-side fetch/import.
- Public-source bootstrap script: `project/backend/scripts/bootstrap_public_data.py`.
- Frontend Dockerfile for `docker compose up --build`.
- Acknowledgements and reference links: `docs/ACKNOWLEDGEMENTS.md`.
- Codex operating guide for future local development.

## Excluded

- `data/`
- `chat_history/`
- `.git`
- `.agents`
- `.codex`
- `.claude`
- `backend/.env`
- `frontend/.env.local`
- `backend/venv`
- `frontend/node_modules`
- `frontend/.next`
- `backend/data/*.db`
- `backend/data/*.db-wal`
- `backend/data/*.db-shm`
- backend runtime logs and temporary batch files
- `__pycache__`
- `.pytest_cache`

## Security / Secret Handling

The package should not contain:

- real `CHAT_API_KEY` values;
- bearer tokens;
- cookies;
- local credential files;
- raw chat exports;
- user-local absolute paths;
- git object history containing previously removed data.

Environment examples are safe placeholders only:

- `project/backend/.env.example`
- `project/frontend/.env.example`
