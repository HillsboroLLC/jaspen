# JASPEN Platform

Jaspen — a thought partner for prioritization and decision-making.

- **Start here:** [AGENTS.md](AGENTS.md) for the working rules, then [docs/00_START_HERE.md](docs/00_START_HERE.md) for what to read and in what order.
- **Local development:** see [docs/02_Architecture_and_Setup/01_DEVELOPMENT.md](docs/02_Architecture_and_Setup/01_DEVELOPMENT.md).
  Quick start: `./scripts/dev_setup.sh`, then `./scripts/dev_backend.sh` and
  `cd frontend && npm start`.
- **Frontend:** React (CRA) in `frontend/` → Vercel (jaspen.ai)
- **Backend:** Flask in `backend/` → DigitalOcean (api.jaspen.ai)
- **Deploys:** GitHub Actions — push to `main` deploys production, `develop`
  deploys staging. Working locally never touches production.
