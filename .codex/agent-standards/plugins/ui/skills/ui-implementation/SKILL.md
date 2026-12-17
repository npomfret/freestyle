---
name: ui-implementation
description: Any visible user interface, web or native (React, SwiftUI, UIKit, AppKit). Use when building or changing screens, components, controls, forms, dialogs, copy, labels, headings, icons, tooltips, spacing, colours or accessibility, including a screen's behaviour (purchase, retry, loading, error states) and small tweaks to a shared control or its text. Covers interface wording, shared design system and thin UI layers. Not for UI tests or server and API work.
---

# UI implementation

Web projects also use `web-factoring`; Apple projects follow the project's Apple HIG skill. Before committing a change to screens, components or copy, spawn `ui-change-reviewer` on the diff (Codex: `spawn_agent`; Claude Code: the Agent tool) and resolve its findings.

Read `docs/testing.md` and the local accessibility and design guides for supported states and devices. Inspect the rendered result at the relevant sizes, text scales and interaction states. Check accessible names, focus, navigation and feedback using the applicable input methods. Record what was inspected and any gaps. A screenshot file alone proves neither appearance nor accessibility.

Design the default interface for experienced users on web and native platforms. Use familiar controls, grouping and concise wording.

- Add headings or subheadings only on explicit request.
- Prefer recognisable icons with accessible names and non-interactive hover/focus tooltips. Use short text actions when icons are ambiguous.
- Put longer explanations in optional info popovers accessible by pointer, touch and keyboard. Handle focus and dismissal.
- Preserve labels, accessibility help, errors, recovery steps, useful empty states and destructive consequences. Localise visible and accessible content through the project catalogue where applicable.
- Omit implementation details unless requested or essential to a decision. Keep diagnostics out unless requested.
- Review changed screens for redundant copy, unrequested headings, opportunities for icons and exposed internals. Leave unrelated cleanup separate.
### Keep the UI layer thin

- Views render model state, handle platform interaction and forward actions. Keep validation decisions, calculations, business rules and transitions in UI-independent models with injected collaborators.
- Unit-test behaviour in memory. Reserve UI automation for rendering, bindings and interactions that need a real screen.
### Shared UI design system

Apply these rules to every UI platform, including web, macOS, iOS and Android. Every app-wide visual decision, primitive and reusable composed component must have a central, discoverable owner.

- Keep app-wide colours, typography, spacing, dimensions, corners, borders, surfaces, elevation, icons, motion and state treatments in a shared design-token layer. Name tokens for semantic roles and use them consistently across applicable surfaces.
- Build shared primitives from those tokens, then build reusable composed components from the primitives. Centralise complex components as deliberately as simple controls. Feature screens compose the shared system.
- Assume every new on-screen element or composition will be reused. Factor meaningful UI pieces into named, discoverable reusable components from first use, including pieces that currently have only one caller. Keep them independently accessible to other features. Do not hide reusable structure inside another component or wait for a second use before extracting it. A component remaining single-use is an acceptable cost of this policy.
- Give shared components ownership of appearance, interaction, accessibility and supported states. Expose meaningful semantic variants. Feature code supplies domain content and layout choices permitted by the component contract.
- Make the system easy to find through cohesive modules, stable names and a maintained entry point or catalogue identifying tokens, primitives and composed components. Keep it current as shared components change.
- Before creating or changing UI, inspect that entry point and search existing components by purpose, appearance and behaviour. Reuse or extend the canonical owner. Do not recreate its appearance locally or copy an implementation into another feature.
- Route shared decisions through their owners. Feature-local values and overrides must not bypass component appearance or state policy. Put genuinely local geometry at the boundary that owns it.
- When introducing a shared replacement, migrate all applicable callers and remove superseded implementations in the same change. Include loading, empty, error, disabled, preview and alternate-layout paths where applicable.
- Verify the system's propagation claim. Changing an app-wide token or shared component must reach every applicable consumer. Inventory callers and justified exceptions, and inspect representative rendered states that exercise distinct rules. Report any unverified surfaces explicitly.
- Keep platform implementations faithful to the same product meaning while respecting platform interaction and accessibility requirements. When one product spans platforms, keep corresponding design decisions aligned and make required platform differences explicit.

*Generated from `npomfret/agent-standards`. Edit the standard there, not this copy.*
