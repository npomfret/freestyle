# Operations Rules

Applies to deploy, Docker, SSH, environment files, and production-adjacent work.

- Production target is `fsd.snowmonkey.co.uk`; deployment is via `npm run deploy` and Docker Compose files in this repo.
- The existing `.env` and `.env.production` setup is legacy behavior; use explicitly supplied files for new runtime configuration. These legacy files may contain secrets: read only what is necessary and never print secret values in summaries.
- Run deploys, production Docker Compose commands and SSH commands when the task calls for them; state it in your report.
- Use the database target explicitly selected for the task in supplied configuration. Use `npm run db:tunnel` only when its target matches the authorized remote target; do not infer the database target from the machine or assume remote access.
