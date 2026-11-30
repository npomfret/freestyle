# Migrate runtime configuration to explicit files

The current application reads dotenv and ambient environment values across entry points and providers, and may default the database and provider implicitly. This conflicts with the shared runtime-configuration standard and makes project identity and credentials depend on ambient state. `.env.example` and `docs/operations.md` describe current behavior, not the desired design.

Inventory application and launcher settings and callers, then migrate to explicitly supplied configuration files validated at startup. Construct immutable typed settings and dependencies at the entry points and inject them. Keep secrets in the project's gitignored iCloud-backed `secrets/` links, preserve intended operational behavior through an explicit migration, and fail clearly for missing or inconsistent settings. Add focused boundary and injection tests and verify callers and deployment workflows.

Evidence: `src/lib/llm.ts`, `src/lib/db.ts`, `src/lib/config.ts`, `src/lib/local-provider.ts`, `src/lib/ollama-provider.ts`, and `package.json` currently read environment or dotenv; `src/discover.ts`, `src/repair.ts`, and `src/recheck.ts` use the runner without a provider override. This migration is separate from the guidance audit and remains open.
