# Contributing

This repository is primarily a personal Codex handoff and quant research kit.

## Ground Rules

- Do not commit real API keys, cookies, bearer tokens, local `.env` files, or credentials.
- Do not commit `node_modules`, Python virtualenvs, Next.js build outputs, SQLite WAL/SHM files, or logs.
- Keep strategy claims tied to evidence: local data, reproducible scripts, API output, or cited external sources.
- Mark financial outputs as research/analysis, not investment advice.
- For current market/news questions, refresh data or cite current sources instead of relying on stale snapshots.

## Recommended Checks Before Commit

```bash
find . -type d \( -name node_modules -o -name venv -o -name .next -o -name .git \) -print
find . -type f \( -name '.env' -o -name '.env.local' -o -name '*.db-wal' -o -name '*.db-shm' -o -name '*.log' \) -print
rg -n "sk-[A-Za-z0-9]|Bearer [A-Za-z0-9._-]{20,}|API_KEY=\S+" .
```

## Development Flow

1. Restore the compact DB with `python3 scripts/init_data.py`.
2. Start backend and frontend as described in `README.md`.
3. Make scoped changes.
4. Validate relevant backend endpoints or frontend pages.
5. Update docs if behavior, APIs, or startup steps changed.

