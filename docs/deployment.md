# Deployment

Before planned service interruption, follow the
[estate maintenance procedure](https://github.com/npomfret/snowmonkey-proxy-common/blob/main/docs/APP-ALERTING.md#deploys-and-planned-work-mute-alerts).
Select `freestyle` in production. Verify the window is active before the first stop or replacement,
including manual work. Check the actual wrapper for coverage and follow the
operator procedure if it does not manage the window.

For a routine production update run `npm run deploy` from clean,
upstream-synchronised `main`. The [wrapper](../scripts/deploy.sh)
typechecks, builds a commit-tagged image and verifies image identity,
health and the served bundle. Use the [host guide](deploy.md) for initial
provisioning, database work and individual operations.

If the checks fail, [inspect the production logs](troubleshooting.md)
and identify the running image before retrying. Correct the tracked
revision and redeploy through the wrapper. Review schema compatibility
first and preserve the live database.
