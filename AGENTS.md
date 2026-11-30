# Freestyle

Freestyle catalogs free and near-free developer resources. The backend is TypeScript on Express/Postgres, pipeline scripts use LLM providers to discover/repair/check resources, and `web/` is a small Vite/React frontend. Postgres uses pgvector and trigram search; Docker is used for deployment.

Lifecycle: not evidenced (status unknown). A production deploy target exists (`root@fsd.snowmonkey.co.uk`, `docker-compose.production.yml`).

## Non-Negotiables

- Before editing, identify the applicable skill and rule files. If no convention covers the change, decide, follow the nearest existing pattern, and note the decision in your report.
- Prefer existing dependencies and patterns. When you introduce a new dependency, abstraction layer, file layout, naming scheme, database mutation pattern, or LLM provider behavior, say why in your report. Run production deploys when the task calls for them and state it in your report.
- Treat the remote database as real production-like data. Anything using `DATABASE_URL`, `npm run db:tunnel`, migrations, deploys, discovery, repair, validity checks, embeddings, or queue processing can affect important data.
- If an approved convention changes, update the relevant `.claude` rule, skill, or reference file in the same change.

## Canonical Commands

- Format: `npm run format -- <files>` or `npm run format`
- Test backend unit tests: `npm test`
- Typecheck both roots: `npm run compile`
- Start API: `npm run server` (requires DB tunnel for DB-backed work)
- Start frontend: `npm run dev:web`
- Build frontend: `npm run build:web`
- Deploy: `npm run deploy` (when the task calls for it; state it in your report)
- Pipeline and DB scripts (`discover`, `repair`, `validity-check`, `embed`, `migrate`, `db:tunnel`, and others) are listed in `package.json`; most write to the remote database, so see Dangerous Areas.

## Routing

- Global standing rules: `.claude/rules/global.md`
- Repo map: `.claude/references/architecture-map.md`

## Dangerous Areas

- Write-capable DB scripts are run when the task calls for them, and stated in your report: `discover`, `add-url`, `repair`, `validity-check`, `embed`, `re-embed`, `migrate`, queue processing, or direct `psql` writes.
- Paid LLM/API calls (provider runs, including while reproducing a bug) are made when the task calls for them, and stated in your report.
- Touching deployment files and running `npm run deploy`, Docker Compose production commands, or SSH commands against `fsd.snowmonkey.co.uk` are done when the task calls for them; state it in your report.
- Do not edit `dist/`, `web/dist/`, `node_modules/`, lockfiles, generated logs, or `tmp/` artifacts unless the task specifically requires it.

## Code intelligence

- Use WebStorm's MCP server (`mcp__webstorm__*`) when the IDE has the project open, for the languages it analyses (not Python): `search_symbol` and `get_symbol_info` to find a symbol, `analyze_calls` for callers and callees, `rename_refactoring` for renames.
- Otherwise use ordinary search: `rg` for the symbol, then read its callers.
- Check a shared function's callers before changing it.
- Never rename symbols with blind find-and-replace. Use `rename_refactoring` when WebStorm is connected; otherwise rename, then `rg` for the old name to confirm nothing is left.

<!-- agent-standards:begin -->
## Operating contract

*Managed by `npomfret/agent-standards`; detailed workflows are skills.*

- Skills come first: your first action on any task is to invoke, with the Skill tool, every skill whose description matches the request, before reading code or running commands. A task usually matches several; load them all, and again when the work moves to a new kind of task, even for a small change. Consult applicable code-quality skills before writing code.
- Scope: do what was asked plus the callers, tests and migrations it needs. Leave unrelated refactors, renames, cleanup, dependency bumps and docs for separate work; suggest them at the end. Never invent commands, paths, field names or APIs; check the source first. Before starting, read the code most like the change, its tests and their helpers, and follow their patterns; never add a second pattern for the same job. Shared standards beat local precedent: where that code breaks one, follow the standard, name the departure in the review brief and report, and suggest migrating the old code. Any other departure needs a reason in both. Before writing a helper, wrapper, driver or module, search all workspaces by behaviour and name for one with the same job and its callers, and extend it; a parallel one needs the user's prior agreement and a recorded reason. A claim that an existing one cannot be used must cite the checked source; an unchecked claim in a task or brief is not evidence. "All" or "every" needs a written inventory before editing, which acceptance cites; a sample is not coverage. Add failure handling only for observed evidence. When readings differ materially, choose the most plausible, state the assumption in your report and proceed. Done means the behaviour works, verification passes, and you report evidence and blockers.
- Gates: only substantive failures block (types, broken behaviour, agreed rules). Cosmetics are autoformatted and never block commits, CI or reviews. Run tests, builds and type checks yourself; no test or lint hooks; formatting hooks only on changed files.
- Machine load: Use CI for full suites when available; locally run only the tests your change needs. No load, stress, performance or CPU-saturating tests without the user's explicit authorisation.
- Other agents share the checkout. Stage only your files; preserve their work when stashing and restoring, and never discard, revert or commit their changes. The shared checkout stays on the default branch; local branches and worktrees are allowed for isolated work.
- Git: work is complete only when verified, reviewed commits are on the default branch and pushed; push work only to that remote branch. For user-requested updates, pull with `--rebase --autostash` and resolve rebase and restored-work conflicts; land with `git merge --ff-only`. Remove the task's local work branches and worktrees when done. Force-pushing is permitted; prefer `--force-with-lease`. Commit, land and push without asking. Repositories stay private.
- Significant work (behaviour, refactor, tests, config, tooling) is reviewed independently before commit: spawn a project reviewer or `change-reviewer` subagent (`spawn_agent` in Codex, the Agent tool in Claude Code), never report a review you did not delegate; resolve every finding. Whatever the brief, a review checks for a duplicated or bypassed existing mechanism or pattern and any "all" or "every" scope against the inventory; briefs carry the search result and never call an unverified design decided. Tests and review do not replace each other.
- Substantial work needs a committed task file under `tasks/`.
- Keep optional work out of the current task and its acceptance criteria; suggest it separately. Surface verified important incidental bugs, missing meaningful tests and security flaws prominently and record them in separate visible task files. Required callers, tests and migrations remain in scope; speculative nits do not create tasks.
- Run commands yourself unless they need the user's login, password, sudo, device or install. Reuse the project's scripts and `tmp/ad-hoc-scripts/`; put multi-step or quoted shell in a named script there. Hand the user one short command, else a script run as `! tmp/ad-hoc-scripts/<purpose>.sh`. Send long output to `tmp/logs/`; read bounded excerpts, never whole logs.
- Secrets never go in source, arguments, output or logs, or the repo; they live in iCloud Drive, reached through gitignored `secrets/` links. Configuration comes only from explicitly supplied files, never environment, dotenv or ambient login.
- Code: construct dependencies at the entry point and inject them; no globals, singletons or hidden construction; immutable by default; structured logs with fixed labels that preserve error causes and stacks; no sleeps in tests. Raise a test timeout or limit only on measured evidence, recorded beside the operation.

- Use concise, simple language; do not assume prior context. Briefly explain the problem before ideas; give detail on request and a short bullet summary when warranted. Before every question, explain the context and decision. Ask questions one at a time when there are many.
- Do the work properly and verify it; never trade correctness for speed or cost.
- When solving problems, offer meaningful solutions in short bullets at the end; rank the best technical solution first regardless of cost or complexity and explain alternatives' trade-offs.
- Fail fast: surface errors with their cause; never swallow, mask or silently fall back from them.
- Keep one canonical implementation: migrate callers and delete superseded code instead of adding shims or compatibility layers.
- Do not invent requirements. Challenge unclear, contradictory, unsafe, odd or unsound instructions with evidence and the decision needed; investigate ambiguity and state errors plainly, without flattery or appeasement. Answer informational questions; act on requests such as 'can you fix this?'. Report decisions, evidence, uncertainty, failed or skipped verification, blind spots and residual risk.
Also read these always-on project rules before work: [backend](.claude/rules/backend.md), [database](.claude/rules/database.md), [frontend](.claude/rules/frontend.md), [global](.claude/rules/global.md), [ops](.claude/rules/ops.md).
In Codex, use native skills and specialists for equivalent Claude invocations; referenced `.claude/` files remain canonical project knowledge.

*Managed by `npomfret/agent-standards`; edit the shared sources there.*
<!-- agent-standards:end -->
