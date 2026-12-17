---
name: browser-testing
description: Browser-driven tests. Use for Playwright or Vitest browser mode tests, page objects, locators, end-to-end flows through a web UI, and failing or flaky browser tests, including "test the login flow" and "the e2e keeps failing". Not for unit tests, iOS tests, or using a browser to look at a page while developing.
---

Read `docs/testing.md` and check the affected package's scripts and runner configuration. Distinguish browser component tests from end-to-end tests. A browser provider does not imply the Playwright Test CLI is available. If no browser suite exists, report that before proposing a command.

Apply the shared UI rules to Playwright and browser-mode tests, including component tests.
### Shared UI testing rules

Load `test-design` for test boundaries, builders, timing audits and failure evidence.

1. **Page objects own the screen.** Give each screen, dialog and shared region one page-object class. Tests express scenarios through driver operations. Keep all UI queries, interaction, assertions and waits inside those objects.
2. **Locate by perception.** Narrow within recognisable containers by role, accessible name, label or literal source-locale text. Fix missing labels. Require exactly one match, never positional selection. Check lists as a whole. Use test identifiers only with a page-object comment explaining why perceivable lookup fails. Build fresh queries.
3. **Audit every wait.** Route all checks, including absence and framework retries, through the shared audited driver. Poll fresh state until matched or the named deadline. Never use fixed delays.
4. **Avoid snapshots.** Reserve one-off reads for diagnostics after failed polling. Assert observable behaviour, focus, semantic state and requests. Exclude styling, internals and tree snapshots.
5. **Verify navigation.** Start through a static entry point or fixture. Keep constructors wait-free. Verify visibility and readiness before acting. Wait for each effect, including modal closure and save confirmation. Return the destination after `verifyLoaded()` checks its landmarks. Name methods by outcome.
6. **Prove transitions.** Verify the initial state and resulting state through the page object. Prevent leftover state from satisfying the test.
7. **Use real input.** Never force actions, bypass handlers or retry submits, creates or deletes. Fix missed input in the app. Only an idempotent action/assertion pair may be retried while awaiting a fix.
8. **Fail early.** Poll screen identity before steps, field values around edits, validation before submission and destination landmarks. Centralise named timeouts and describe what was visible on failure.
9. **Stub external boundaries.** Install validated stubs before launch or navigation. Leave application components, hooks and models real. For mid-test changes, replace the stub, trigger the real refresh and verify the UI.
10. **Treat flakiness as failure.** Disable automatic retries. After a timing fix repeat the affected test according to observed failure frequency. Explain the count and report passes and attempts.

### Departures

Rules 3, 4, 7 and unique matching in rule 2 have no exceptions. For other departures comment with the rule, constraint and what would remove it.
### On the web

- Keep page access, URL assertions and fresh locator construction in page objects. Use protected locator methods. Never cache element handles or observations.
- Narrow by role and accessible name, then label, placeholder, visible text or alt text in that order. For example, find the Expenses region, the Rent row and its Delete button. Give icon buttons a matching accessible name and tooltip.
- Name unnamed sections in markup with `aria-labelledby`. Avoid CSS, XPath, DOM structure, attributes and positional selectors. Reserve `data-testid` for documented exceptions under rule 2.
- Wrap retrying assertions in the audited driver. With Playwright Test use `not.toBeVisible()` or `toHaveCount(0)` for disappearance and `expect.poll()` for non-locator values. Never use timer delays or network idle for readiness.
- For page navigation, enter via static `navigateTo(page)` or its fixture. Verify both URL and destination landmarks. For component mounts use the existing render fixture and verify observable readiness without requiring navigation. Include relevant URLs and visible state in failures, preserving the cause.
- Use real browser events. Never use force or synthetic dispatch. Limit `toPass` to rule 7 recovery.
- Install request stubs before render or navigation using the project's fixture, such as MSW or Playwright's `page.route`. With Playwright Test set `retries: 0` and use `--repeat-each` for deliberate timing verification. With other runners use their native assertion, interception and repeat mechanisms and disable retries.

*Generated from `npomfret/agent-standards`. Edit the standard there, not this copy.*
