# Freestyle Conventions

## TypeScript

- Prefer precise exported types at module boundaries.
- Keep runtime validation at input boundaries: HTTP request handlers, CLI args, configuration files, provider responses, and DB rows where shape is uncertain.
- Use existing discriminated unions and literal types where available; do not widen domain fields to string for convenience.
- For new or changed configuration, load explicitly supplied files, validate once at startup and inject typed settings. Existing dotenv and environment reads are legacy behavior, not an exception to the shared runtime-configuration standard.

## Errors

- Let errors bubble through internal layers by default.
- Catch at process, route, or provider boundaries to report, translate, or add context.
- Use `serializeError(err)` for exception logs so stack traces are preserved.
- Avoid repeated logging of the same exception at multiple layers.

## Auditing

The `auditing` standard owns the shape. Here it is `log` from `src/lib/logger.ts`:
`log.info('resource repaired', { id })`.

## Tests

- For bug fixes, add or update a failing test first when the behavior is testable without major harness work.
- For provider parsing, quota, retry, markdown, catalog, and CLI behavior, prefer focused unit tests close to the module.
- For frontend changes, use typecheck/build as the minimum unless a test harness exists for the touched behavior.

## HTTP API

- Validate and clamp query params at the route boundary.
- Keep error payloads stable: do not invent per-route error shapes without a convention decision.
- Preserve markdown negotiation behavior where endpoints already use `sendFormatted`.
- Consider headers, caching, and content type when adding new endpoint behavior; do not treat response body shape as the whole API contract.
