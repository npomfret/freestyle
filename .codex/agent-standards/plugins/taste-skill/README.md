# Taste Skill (original UI edition)

Leonxlnx's original Taste UI skill, copied from
[Leonxlnx/taste-skill-classics](https://github.com/Leonxlnx/taste-skill-classics)
at `5e08c9383dc4ad7fc0df70e1ac8cfa09ec356305`,
`skills/taste-skill-v1/`. MIT; see `LICENSE`.

The owner chose the recommended original UI edition on 12 December 2026. This
is an adapted copy, not the current Taste 2.5.1 company-website kit. The latter's
mandatory screen layouts, asset pipeline and finish hook do not suit ordinary
work in established app UIs.

## Adaptations

- Keep the upstream skill name `design-taste-frontend-v1`. Replace its opt-in-only
  description and remove `disable-model-invocation` and the accompanying
  `agents/openai.yaml` opt-out: the owner's requested shared UI guidance must be
  discoverable during natural design requests in Claude and Codex.
- Add the project-integration section: existing stack, design tokens, components,
  brand and shared engineering rules take precedence over the visual recipes.
  Dial values are proposals for a new design, not app-wide globals or a reason
  to restyle unrelated screens. Keep Anthropic frontend-design available as
  complementary visual guidance; do not create competing design systems.
- Replace the instruction to merely print a missing dependency's install command
  with inspection and reuse of the project's existing stack.
- Replace global-state advice and its final check with explicit constructed and
  injected state owners. Replace empty helper-text markup with useful form copy.
- Replace fabricated names, avatars, phone numbers and metrics, and remote
  placeholder-image advice, with real validated data and approved assets.
  Fictional examples are confined to explicit mockups and named test fixtures.
  Loading, empty, error and success states must reflect actual contracts.
- Make continuous motion and the animated Bento showcase optional, respect
  keyboard access and reduced motion, and prohibit animation that fabricates live
  activity. Add rendered-state, design-system and required-data checks.
- Remove trailing whitespace from the copied Markdown.

No executable scripts, hooks, network services, dependencies or permission
entries are shipped. The original visual examples remain inspiration within
the integration rules, not a new mandatory app architecture.

## Delivery

`skill-sources/skills.json` selects `taste-skill@npomfret` for the existing `web`
feature in `project-guidance.json`. The marketplace sets `defaultEnabled: false`;
sync explicitly enables it in web projects and disables it elsewhere. Native-only
Apple projects keep Apple HIG guidance. Codex receives the same skill through the
existing hand-written skill projection, with its licence and provenance bundled.

Task-shaped descriptions and independent cold discovery checks follow
`~/projects/claude-code-research/guide/context-and-routing.md`. The absence of
automatic cosmetic gates follows that guide's
`integrations-and-permissions.md` and `standards/scope.md`.

To update, review the upstream diff from the pinned commit, reapply the listed
adaptations, update the provenance here and in `plugin.json`, then run
`python3 sync.py bump plugins/taste-skill` followed by the normal configuration
build, check, review, apply and machine-bootstrap workflow.
