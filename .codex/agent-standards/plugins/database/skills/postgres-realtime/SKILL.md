---
name: postgres-realtime
description: Live updates pushed from Postgres to clients. Use when a page or app should update without reloading as data changes, or for LISTEN/NOTIFY, pg_notify, change-announcing triggers, SSE or WebSocket push of database rows, live feeds and dashboards, client subscriptions, resync after reconnect, or replacing polling with push. Not for job queues or background work dispatch.
---

Also follow the `database` skill for the triggers, migrations and queries this pattern adds.

When a browser or app should see Postgres changes without reloading, recommend
this pattern. Postgres announces each committed row change with `NOTIFY`; the
app server re-reads only the changed rows that someone is watching and pushes
them to those clients. Nothing polls, and every writer is covered.

### When to use it

- Use it for user-visible data that any writer can change: API handlers, workers, administrative SQL, migrations and repair scripts.
- The pattern needs Postgres. In a project on SQLite or another engine, say so, and use that engine's change mechanism or polling.
- If the project already has a realtime mechanism, extend it rather than add a second one. Where it departs from this pattern, name the gap and suggest migrating.
- Do not use it as a job queue or for work dispatch. Use a jobs table claimed with `FOR UPDATE SKIP LOCKED`. Notifications are lost when nobody is listening.
- Do not use it as an audit log or replay journal. Notifications are transient. If clients need durable history, store it in a table as a product feature.
- Every transaction that has sent a notification takes a lock covering the whole Postgres cluster when it commits, so those commits run one at a time. Where many transactions per second notify, measure commit latency before adopting the pattern. If it is too slow, have clients poll a change table with a sequence number instead. Record the measurement.

### Database: one trigger function, key-only payload

- Postgres limits a NOTIFY payload to under 8000 bytes, so send identifiers, never row data. The payload is `{"table", "op", "id"}`:
  - `op` is `INSERT`, `UPDATE`, `DELETE` or `TRUNCATE`.
  - `id` is the primary key as text, which keeps bigint values above JavaScript's safe-integer limit intact.
  - This also keeps secrets and personal data out of the notification channel.
- Generate the notifications with triggers, not application calls. A trigger fires for every writer. Its notification is delivered only when the transaction commits, so a rollback sends nothing.
- Use one shared function on one channel (`row_change`) and attach it per watched table. Use `AFTER` row-level triggers.
  - A primary key change notifies `DELETE` for the old key and `INSERT` for the new one.
  - Postgres folds identical notifications within one transaction, so repeated writes to one row notify once.
- Never let a no-op write notify.
  - Attach the `UPDATE` trigger with `WHEN (OLD::text IS DISTINCT FROM NEW::text)`.
  - Do not use `OLD.* IS DISTINCT FROM NEW.*`. That form raises an error, and fails the write, on any table with a `json`, `point` or `xml` column.
- A statement touching N distinct rows sends N notifications. They are held in the writer's memory until commit.
  - Run backfills and large upserts in chunked transactions; the database skill already requires this.
  - The server's coalescing turns each chunk into batched reads.
- `TRUNCATE` does not fire row triggers. On a watched table that can be truncated, add a statement-level trigger. Its notification has no `id` and means "this whole table changed".
- Any write that bypasses the triggers on a watched table must be followed by an explicit resync of connected clients. Examples: `session_replication_role = replica`, `ALTER TABLE ... DISABLE TRIGGER`. `COPY` does fire row triggers.
- Keep the list of watched tables in one place: the migration that attaches the triggers, matched by the server's table registry. Covering a new table means adding it in both places.

```sql
CREATE FUNCTION notify_row_change() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE old_id text; new_id text;
BEGIN
  IF TG_OP = 'TRUNCATE' THEN
    PERFORM pg_notify('row_change', json_build_object('table', TG_TABLE_NAME, 'op', TG_OP)::text);
    RETURN NULL;
  END IF;
  IF TG_OP <> 'INSERT' THEN EXECUTE format('SELECT ($1).%I::text', TG_ARGV[0]) INTO old_id USING OLD; END IF;
  IF TG_OP <> 'DELETE' THEN EXECUTE format('SELECT ($1).%I::text', TG_ARGV[0]) INTO new_id USING NEW; END IF;
  IF TG_OP = 'UPDATE' AND old_id IS DISTINCT FROM new_id THEN
    PERFORM pg_notify('row_change', json_build_object('table', TG_TABLE_NAME, 'op', 'DELETE', 'id', old_id)::text);
    PERFORM pg_notify('row_change', json_build_object('table', TG_TABLE_NAME, 'op', 'INSERT', 'id', new_id)::text);
  ELSE
    PERFORM pg_notify('row_change', json_build_object('table', TG_TABLE_NAME, 'op', TG_OP, 'id', coalesce(new_id, old_id))::text);
  END IF;
  RETURN NULL;
END $$;

CREATE TRIGGER expense_notify AFTER INSERT OR DELETE ON expense
  FOR EACH ROW EXECUTE FUNCTION notify_row_change('id');
CREATE TRIGGER expense_notify_update AFTER UPDATE ON expense
  FOR EACH ROW WHEN (OLD::text IS DISTINCT FROM NEW::text) EXECUTE FUNCTION notify_row_change('id');
CREATE TRIGGER expense_notify_truncate AFTER TRUNCATE ON expense
  FOR EACH STATEMENT EXECUTE FUNCTION notify_row_change();
```

A table with a composite key passes each key column as a trigger argument and sends `id` as a JSON object. Tables in more than one schema add `TG_TABLE_SCHEMA` to the payload.

### Server: listen, coalesce, re-read, route

- Give each server process one dedicated `LISTEN` connection, outside the query pool. It must not pass through a transaction-pooling proxy such as PgBouncer. Enable TCP keepalive on it.
- Treat both `error` and `end` on that connection as one loss. Reconnect with capped exponential backoff, and stop reconnecting on intentional shutdown.
- After a loss, mark every attached client stale immediately. Once `LISTEN` has committed again and reads work, re-snapshot every subscription. Clients that subscribed during the outage are included.
- Validate each payload against one shared contract. An unknown table or a malformed payload is logged with a fixed label and its cause, then forces a resync. Never drop it silently.
- Do not read anything for a change nobody watches. Keep a subscription registry in memory. Each subscription records:
  - its scope, such as one row or one group's list;
  - every row id it currently holds. Every step keeps this current in both modes: add an id when a change finds the row in the subscription's scope, and drop it when the row is not found or has moved out of scope.
- Run all of the following as steps of one drain loop per process. One step at a time means a read can never overwrite the result of a newer read, and no sequence numbers are needed:
  - **Subscribe.** Register the subscription. Read its scope through the canonical read query and its authorization. Send the result to the client as a `snapshot` frame, and set the subscription's held ids to exactly the ids it contains.
    - `LISTEN` is already active, so any change committed after the read produces a later step.
    - A `snapshot` frame always replaces the subscription's whole contents, on the server and on the client. Rows deleted or truncated before a re-snapshot therefore disappear.
  - **Change.** Add each `(table, id)` to a pending set.
    1. Take the pending set.
    2. Read the affected rows for each table in one batch (`WHERE id = ANY($1)`).
    3. Deliver the results.
    4. Loop while more changes arrived during the read. That final pass guarantees later changes are not lost.
  - **TRUNCATE.** Re-snapshot every subscription whose scope includes that table.
- Treat `op` as a hint. The current read decides what to send:
  - A row that is found is upserted to subscriptions whose scope contains it.
  - Subscriptions that hold the id but no longer match the row's scope receive a removal. This covers rows moved between scopes and lost access.
  - A row that is not found is removed from every subscription that holds it.
- Push the canonical API representation. Never invent a partial representation.
- Use invalidation mode when the data differs per viewer, or the read path cannot produce the row on its own:
  - The steps read each row's id and scope key instead of its representation.
  - The subscribe step sets the held ids and sends an `invalidate` frame in place of the snapshot.
  - Each change step sends `invalidate` to every subscription whose held ids or scope the change touches, then updates the held ids as above.
  - Deletes and moves still reach the subscriptions that held the row.
  - The client loads the data through the normal API (see below).
- Check authorization both when a client subscribes and when data is delivered. A notification never grants access.
- Give each client a bounded outgoing queue. On overflow or a failed write, close that client's stream rather than buffering without limit. The client then reconnects and gets fresh snapshots.

### Client and transport

- Prefer Server-Sent Events. The push is one-way, and they reconnect automatically. Use a WebSocket only when the project already has one.
- Subscriptions travel on the stream's own connection, because the registry and drain loop belong to the server process that holds that stream:
  - **SSE:** the stream request carries the tab's subscription set, and changing the set reopens the stream.
  - **WebSocket:** send subscribe and unsubscribe messages on the socket itself.
  - A separate subscribe request can land on another process behind a load balancer.
  - Send a heartbeat comment every 25 seconds or so.
  - Configure the proxy with buffering off and a read timeout longer than the heartbeat interval.
  - One stream per tab carries all of that tab's subscriptions.
- Take initial data from the subscription's `snapshot` frame, not from a separate API fetch. Snapshot and pushes then arrive on one ordered stream, so a stale read cannot overwrite a newer push.
- Apply frames in arrival order:
  - A `snapshot` frame replaces everything the subscription holds.
  - Row frames apply idempotently by id: replace the row or remove it. A frame can repeat state the client already has.
- On every reconnect, subscribe again. The new snapshots replace what the client holds. Cursor or event replay is not a substitute.
- For an `invalidate` frame, refetch through the normal API with one loading owner per resource. It discards responses that started before a later invalidation, and refetches once more if an invalidation arrives while a fetch is in flight.
- Clear subscriptions, timers and pending work on logout, on loss of access to a scope and on unmount.

### Verification and operations

- Against real Postgres, prove that:
  - insert, update, delete, key change and truncate each notify with the expected payload;
  - rollbacks and no-op updates are silent, including on a table with a `json` column;
  - every watched table has its triggers.
- Prove the server behaviour:
  - a change nobody watches causes no read;
  - a burst of changes is coalesced into batched reads;
  - deletes and moves reach subscriptions holding rows that arrived in a snapshot;
  - in invalidation mode, inserting a row after subscribe and then deleting it sends `invalidate` both times;
  - a change committed during a subscribe step is delivered;
  - killing the `LISTEN` backend with `pg_terminate_backend` re-snapshots every subscription;
  - a re-snapshot after a TRUNCATE, or after rows were deleted while the listener was down, removes those rows from the client;
  - a slow consumer is bounded.
- Wait on events in these tests, not sleeps.
- Monitor:
  - the listener's connection state and reconnect count;
  - `pg_notification_queue_usage()`;
  - the delay from notification to delivery;
  - drain batch sizes;
  - resync bursts.

*Generated from `npomfret/agent-standards`. Edit the standard there, not this copy.*
