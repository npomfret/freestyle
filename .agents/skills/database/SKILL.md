---
name: database
description: Database work. Use for schema, tables, constraints, indexes, migrations, SQL and queries, transactions, ORMs and query builders, Postgres or SQLite, slow queries and EXPLAIN, storing third-party API or webhook payloads, backfills and N+1 problems, including "add a table" and "save the response from X". Not for in-memory data structures.
---

Before choosing a database target, migration or recovery command, read `docs/database.md`.

Before committing a change to schema, migrations or queries, spawn `database-change-reviewer` on the diff (Codex: `spawn_agent`; Claude Code: the Agent tool) and resolve its findings.

Prefer Postgres in Docker with project-owned SQL or a thin builder. Use the engine's features directly. Store each fact once in its owning place and derive other shapes from it.

This guidance applies to projects that use a database. Apply the same integrity, atomicity and query-design principles to other engines according to their supported capabilities.

### Patterns to avoid

- SQL values concatenated into statements; bind parameters instead.
- Floating point for money/quantities, naive/string timestamps, applied migrations edited in place, N+1 queries, or connections without statement timeouts.
- Stored derivations maintained by application writers.

### Data shape

- Normalize facts and refer to related rows by key. Derive totals, balances, date parts and other computed values in queries, views or generated columns. A deliberately historical fact (such as price charged) is distinct and named accordingly.
- Denormalizing tables or copying fields out of JSON into separately maintained columns duplicates facts. Those copies can drift when a write, backfill or migration updates only one representation.
- Use views to denormalize related rows or destructure JSON when the resulting shape helps callers, including for reporting. Use materialized views when caching that shape is warranted. Both are exempt from the restrictions on duplicating facts and extracting JSON fields because the database derives their results from authoritative data.
- Materialized results can be stale between refreshes. Record who owns the refresh, what triggers it and how stale the result can be. Concurrent refresh requires a suitable unique index. For other stored derivations, require a measured read cost and have the database maintain the result.
- Preserve third-party messages in their original complete shape, with request, provider and time metadata, so the message can be returned to the provider and improved parsers can re-derive without refetching. Keep source records immutable. Corrections are new records. Do not rename, drop or flatten provider evidence. For JSON, object field ordering and whitespace may change, while values, structure and array ordering must be preserved.
- Prefer storing third-party payloads whole, using a document representation such as Postgres JSONB when it preserves the required content. JSONB supports querying fields directly. Retain original text or bytes when parsing would discard meaningful evidence, such as duplicate object keys. Extract separate columns or derived representations only for a concrete processing or representation need, while retaining the complete source payload.
- Use timestamptz/UTC, numeric or integer minor units, consistent identities, and checked/foreign-key-backed finite values. Keep application-owned relational facts normalized. The whole-payload preservation rule applies to third-party evidence.

### Integrity and writes

- Enforce every applicable invariant with database constraints wherever the engine supports them. Define primary keys, foreign keys, unique constraints, check constraints and NOT NULL requirements to prevent invalid data and broken references. State every foreign key's ON DELETE behavior.
- If the engine cannot enforce a reference, first try a real key column. Otherwise document and implement the integrity owner (trigger or reporting job); use deferrable constraints for circular insert order where suitable.
- Keep edge validation for useful errors, alongside database enforcement.
- Every modification uses an explicit transaction, including single-statement writes. The SQL-owning layer owns the transaction boundary and passes its transaction to participating repositories; decision reads belong inside it.
- Group all inserts and updates belonging to one logical operation in the same transaction so a failure rolls back the entire operation. Independently committed steps do not satisfy atomicity. For an engine without the required transaction capability, identify the limitation, implement the strongest guarantee the engine allows, and state the weaker guarantee and why in the report.
- Keep each unit of work atomic, transactions short and free of network calls. Batch/backfill in restartable chunks. Use database constraints/locks to settle races and an explicit retry policy for serialization/deadlock failures.

### Queries and observability

- Design every query for index-backed access and provide appropriate indexes for its filtering, joins and ordering. A currently small dataset does not justify omitting index support. Foreign keys are not automatically indexed by Postgres. Verify plans with EXPLAIN (ANALYZE, BUFFERS) on realistic data and investigate scans as data grows. The optimizer may choose a scan for small datasets even when a suitable index exists. Required full-dataset operations and queries without a viable index path need an explicit design decision, recorded in the report and beside the query.
- Prefer named columns, keyset pagination for large/live sets, and streaming or batching for large results. Use joins/aggregates instead of a query per row.
- Instrument the common SQL boundary in every environment. Record pool wait separately from execution, and count queries/total database time per request or job to expose N+1 behavior.
- Slow-query records must support diagnosis/reproduction: fixed event label, statement/placeholders, redacted parameters, row count, timings, source and request/job ID, transaction duration and the plan captured for the slow statement. Obtain plans safely; do not blindly re-execute mutating statements.
- Keep thresholds/budgets as documented configuration. Give genuinely slow named operations their own exception rather than weakening shared limits.
- Use database-side pg_stat_statements and slow-statement logging as a backstop (auto_explain where useful). Look at total time as well as individual latency. Redact parameters by field/column according to the auditing standard.

### Migrations and tests

- Use checked-in, numbered, single-concern SQL migrations, normally forward-only. Never edit an applied migration. Land schema, consumers and regenerated types together.
- Verify against empty and realistic existing data before deployment. Plan for size, locks and restartability: staged constraints/backfills, concurrent indexes and delayed destructive removals.
- Migrations run transactionally except statements that require their own nontransactional migration, such as CREATE INDEX CONCURRENTLY.
- Test constraints, SQL and transactions against the real engine/production version, with independent test data. Run migrations and measure plans for performance-driven query changes.

Transactions, applicable integrity constraints, index-backed query design and complete third-party message preservation are requirements. The remaining guidance provides defaults. Record a verified constraint or realistic measurement for a departure from a default. If the same reason recurs, improve the design rather than repeat exceptions.

*Generated from `npomfret/agent-standards`. Edit the standard there, not this copy.*
