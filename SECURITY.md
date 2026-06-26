# Security Policy

## Secrets

No real secrets should be committed to this repository.

Sensitive files intentionally excluded:

- `project/backend/.env`
- `project/frontend/.env.local`
- Codex local state directories
- Python and Node dependency folders
- SQLite runtime WAL/SHM files
- local logs

Use the provided examples instead:

- `project/backend/.env.example`
- `project/frontend/.env.example`

## Data

This repository intentionally does not include local market databases, strategy
runtime outputs, or chat exports. Users should fetch or import their own data in
their target environment.

## Reporting Issues

For a private repository, report security concerns directly to the repository
owner. Do not open a public issue with sensitive details.
