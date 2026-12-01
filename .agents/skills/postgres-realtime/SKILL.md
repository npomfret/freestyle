---
name: postgres-realtime
description: Live updates pushed from Postgres to clients. Use when a page or app should update without reloading as data changes, or for LISTEN/NOTIFY, pg_notify, change-announcing triggers, SSE or WebSocket push of database rows, live feeds and dashboards, client subscriptions, resync after reconnect, or replacing polling with push. Not for job queues or background work dispatch.
---

Also follow the `database` skill for the triggers, migrations and queries this pattern adds.

When a browser or app should see Postgres changes without reloading, recommend
this pattern. Postgres announces each committed change with `NOTIFY`, carrying
the key that clients subscribe to. The app server tells only the clients
watching that key, and either they refetch or the server pushes the fresh data.
Nothing polls, and every writer is covered.

Each project owns its realtime design. This is the recommended default. A
project may depart from it for its own data and load; record the departure and
its reason in the project's docs.

### When to use it

- Use it for user-visible data that any writer can change: API handlers, workers, administrative SQL, migrations and repair scripts.
- The pattern needs Postgres. In a project on SQLite or another engine, say so, and use that engine's change mechanism or polling.
- If the project already has a realtime mechanism, extend it rather than add a second one. Where it departs from this pattern without a recorded reason, name the gap and suggest the change.
- Do not use it as a job queue or for work dispatch. Use a jobs table claimed with `FOR UPDATE SKIP LOCKED`. Notifications are lost when nobody is listening.
- Do not use it as an audit log or replay journal. Notifications are transient. If clients need durable history, store it in a table as a product feature.
- Every transaction that has sent a notification takes a lock covering the whole Postgres cluster when it commits. That lock is taken once per transaction, however many notifications it sent, and it makes those commits run one at a time. Where many writing transactions per second touch watched tables, measure commit latency before adopting the pattern. If it is too slow, have clients poll a change table with a sequence number instead. Record the measurement.

### Database: one trigger function, key-only payload

- Postgres limits a NOTIFY payload to under 8000 bytes, so send identifiers, never row data. The payload is `{"table", "op", "id"}`:
  - `op` is `INSERT`, `UPDATE`, `DELETE` or `TRUNCATE`.
  - `id` is the subscription key, sent as text. Text keeps bigint values above JavaScript's safe-integer limit intact.
  - This also keeps secrets and personal data out of the notification channel.
- Each watched table has one key column, and `id` is its value. Choose the key clients subscribe to:
  - the scope column (market, address, group) for tables shown as lists, and for append-heavy tables;
  - the primary key only for tables shown one row at a time.
- A detail view of a row in a scope-keyed table subscribes to that row's scope key, and refetches when the scope changes. One key column means a group id and an expense id can never be confused. A project that needs per-row precision on such a table records that departure.
- Postgres folds identical notifications within a transaction. A batch of rows for one scope therefore delivers one notification. Measured on Postgres 16: 1,000 rows for one market delivered one notification, and 100,000 rows across 50 markets delivered 50.
- Generate the notifications with triggers, not application calls. A trigger fires for every writer. Its notification is delivered only when the transaction commits, so a rollback sends nothing.
- Use one shared function on one channel (`row_change`). Attach it per watched table with `AFTER` row-level triggers, passing the key column as the argument.
  - A change to the key column notifies `DELETE` for the old key and `INSERT` for the new one, so a row moving between scopes reaches both.
- Row triggers cost time on bulk writes. On Postgres 16, a 100,000-row insert took 463 ms with the trigger and 85 ms without, about 4 µs per row. Measure hot append paths before attaching the trigger.
- Never let a no-op write notify.
  - Attach the `UPDATE` trigger with `WHEN (OLD::text IS DISTINCT FROM NEW::text)`.
  - Do not use `OLD.* IS DISTINCT FROM NEW.*`. That form raises an error, and fails the write, on any table with a `json`, `point` or `xml` column.
- Run backfills and large upserts in chunked transactions; the database skill already requires this. Notifications are held in the writer's memory until commit.
- `TRUNCATE` does not fire row triggers. On a watched table that can be truncated, add a statement-level trigger. Its notification has no `id` and means "this whole table changed".
- Any write that bypasses the triggers on a watched table must be followed by an explicit resync of connected clients. Examples: `session_replication_role = replica`, `ALTER TABLE ... DISABLE TRIGGER`. `COPY` does fire row triggers.
- Keep the list of watched tables, with each one's key column, in one place: the migration that attaches the triggers, matched by the server's table registry. Covering a new table means adding it in both places.
- A child table without the scope column sends its parent's key. Two rules apply:
  - The parent table must be watched under the scope key. Its own delete or key-change notification then covers the old scope whenever the parent is gone or has moved.
  - The server maps the parent key to the scope with one batched read. A mapping that finds no parent sends nothing, because the parent's notification already covers it.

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

-- 'group_id' is the key clients subscribe to; pass 'id' only for tables shown one row at a time.
CREATE TRIGGER expense_notify AFTER INSERT OR DELETE ON expense
  FOR EACH ROW EXECUTE FUNCTION notify_row_change('group_id');
CREATE TRIGGER expense_notify_update AFTER UPDATE ON expense
  FOR EACH ROW WHEN (OLD::text IS DISTINCT FROM NEW::text) EXECUTE FUNCTION notify_row_change('group_id');
CREATE TRIGGER expense_notify_truncate AFTER TRUNCATE ON expense
  FOR EACH STATEMENT EXECUTE FUNCTION notify_row_change();
```

A composite key passes each column as a trigger argument and sends `id` as a JSON object. Tables in more than one schema add `TG_TABLE_SCHEMA` to the payload.

### Server: listen, route by key, refetch or push

- Give each server process one dedicated `LISTEN` connection, outside the query pool. It must not pass through a transaction-pooling proxy such as PgBouncer. Enable TCP keepalive on it.
- Treat both `error` and `end` on that connection as one loss. Reconnect with capped exponential backoff, and stop reconnecting on intentional shutdown.
- After a loss, mark every attached client stale immediately. Once `LISTEN` has committed again and reads work:
  - send every client a `resync`, so it refetches its invalidation scopes;
  - re-read every pushed scope as drain-loop steps and send each one a `replace`.
  - Clients that subscribed during the outage are included.
- Validate each payload against one shared contract. An unknown table or a malformed payload is logged with a fixed label and its cause, then forces a resync. Never drop it silently.
- Keep a subscription registry in memory, keyed by `(table, key)`.
  - Record every watched table that feeds each subscription, including mapped child tables.
  - A notification nobody subscribes to is dropped with no database read, except the batched parent mapping for child tables.
  - A `TRUNCATE` reaches every subscription its table feeds.
- **Invalidation, the default.**
  - Send `invalidate {table, key}` to every subscriber of that key, and let the client refetch through the normal API.
  - The server reads nothing, apart from the batched parent-key mapping for child tables.
  - Refetching reuses the API's queries, shapes and authorization, so the server never re-implements a list's filter, sort or paging.
  - Coalesce bursts: send at most one invalidation per key while the previous one is still queued for that client.
- **Pushing data, an optimization for simple scopes.** Use it only where the scope's data is cheap to re-read whole, such as one row or one parent's short list of children.
  - On a change, re-read the whole scope through the canonical read query and send it as a `replace` frame.
  - The frame replaces everything the client holds for that scope, so deletes and moves need no special handling.
  - Run these reads, and the read made when a client subscribes, as steps of one drain loop per process:
    1. Gather changed keys into a pending set.
    2. Read the pending scopes in a batch.
    3. Deliver the results.
    4. Repeat while more changes arrived during the read.
  - One step at a time means an older read can never overwrite a newer one.
  - Push the canonical API representation; never invent a partial one.
- Check authorization both when a client subscribes and when data is delivered. A notification never grants access.
- Give each client a bounded outgoing queue. On overflow or a failed write, close that client's stream rather than buffering without limit. The client then reconnects and refetches.

### Client and transport

- Prefer Server-Sent Events. The push is one-way, and they reconnect automatically. Use a WebSocket only when the project already has one.
  - Send a heartbeat comment every 25 seconds or so.
  - Configure the proxy with buffering off and a read timeout longer than the heartbeat interval.
  - One stream per tab carries all of that tab's subscriptions.
- Subscriptions travel on the stream's own connection, because the registry belongs to the server process that holds that stream:
  - **SSE:** the stream request carries the tab's subscription set, and changing the set reopens the stream.
  - **WebSocket:** send subscribe and unsubscribe messages on the socket itself.
  - A separate subscribe request can land on another process behind a load balancer.
- Fetch initial data only after the server confirms the subscription with a `subscribed` frame. A change committed before the confirmation is then in the fetch, and any later change produces an `invalidate`.
- Load each resource through one loading owner. It discards any response that started before a later `invalidate` for that key, and refetches once more if an `invalidate` arrives while a fetch is in flight.
- For pushed scopes, take the data only from `replace` frames. Never fetch a pushed scope through the API, because that read bypasses the drain loop and could overwrite a newer `replace`.
- On every reconnect, subscribe again: the server sends fresh `replace` frames for pushed scopes. Then refetch every invalidation scope currently displayed. Do the same refetch on any `resync`. Cursor or event replay is not a substitute.
- Clear subscriptions, timers and pending work on logout, on loss of access to a scope and on unmount.

### Verification and operations

- Against real Postgres, prove that:
  - insert, update, delete, a key change and truncate each notify with the expected payload;
  - a batch of rows for one key delivers one notification;
  - rollbacks and no-op updates are silent, including on a table with a `json` column;
  - every watched table has its triggers.
- Prove the server and client behaviour:
  - a notification nobody subscribes to causes no read, apart from the parent mapping for child tables;
  - a change committed just before the `subscribed` frame is in the initial fetch;
  - a stale response is discarded when an `invalidate` arrives during the fetch;
  - a row moving between keys updates both scopes;
  - a child-table change reaches its parent's scope, including when the parent is deleted or moved;
  - after a listener loss, pushed scopes receive fresh `replace` frames, and no client API read overwrites them;
  - killing the `LISTEN` backend with `pg_terminate_backend` makes every client refetch;
  - a slow consumer is bounded.
- Wait on events in these tests, not sleeps.
- Monitor:
  - the listener's connection state and reconnect count;
  - `pg_notification_queue_usage()`;
  - the delay from notification to delivery;
  - invalidation and refetch rates;
  - resync bursts.

*Generated from `npomfret/agent-standards`. Edit the standard there, not this copy.*
