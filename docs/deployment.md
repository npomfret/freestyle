# Deployment

For a routine production update run `npm run deploy` from clean,
upstream-synchronised `main`. The [wrapper](../scripts/deploy.sh)
typechecks, builds a commit-tagged image and verifies image identity,
health and the served bundle. Use the [host guide](deploy.md) for initial
provisioning, database work and individual operations.

If the checks fail, [inspect the production logs](troubleshooting.md)
and identify the running image before retrying. Correct the tracked
revision and redeploy through the wrapper. Review schema compatibility
first and preserve the live database.
