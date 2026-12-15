# Troubleshooting

See the [process log map](operations.md). For an API error run
`tail -40 tmp/logs/server.log`. For a pipeline failure use the corresponding
`repair.log`, `discover.log` or `validity-check.log`. Earlier runs are in
`tmp/logs/archive/`. Correlate JSON entries with the affected browser's
request time and status.

For the deployed service, use the [host checkout and Compose procedure](deploy.md).
`npm run deploy:logs` follows the production app container on that host until
interrupted. Save the relevant redacted window under `tmp/logs/` before a restart.
