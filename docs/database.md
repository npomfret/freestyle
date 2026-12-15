# Database

Review the [database rules](../.claude/rules/database.md) and
[connection selection](../src/lib/db.ts). Confirm the local target and
exclude a remote tunnel before `npm run migrate`. The [runner](../src/migrate.ts)
applies [schema.sql](../db/schema.sql) then sorted `db/migrate-*.sql` files
on each run. Check repeatability and the upgraded schema on disposable data.
For failures inspect the last logged file and committed state before retrying.
