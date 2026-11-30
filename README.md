# Freestyle

Freestyle catalogs free and near-free datasets, APIs, services and other developer resources. It combines an Express/Postgres backend, discovery and maintenance pipelines, and a Vite/React frontend.

## Getting started

Install dependencies with `npm install` at the root and in `web/`, then copy `.env.example` to `.env` and configure it. The normal database is remote: start `npm run db:tunnel` in a separate terminal before DB-backed commands. Local Docker Postgres is also supported. See [operations](docs/operations.md) for setup, providers, commands and debugging.

- `npm run server` starts the API; `npm run dev:web` starts the frontend.
- `npm test` runs backend tests; `npm run compile` checks both TypeScript roots.
- `npm run build:web` builds the frontend.
- [Deployment](docs/deploy.md) covers server setup and deployment.

Pipeline jobs and migrations can change real database records; provider calls can incur costs. Review the [operations guide](docs/operations.md) before running them.
