# Guidance audit

The project guidance and human documentation overlapped, and `/merge` contradicted the shared Git delivery workflow. Keep production and data procedures discoverable while consolidating the entry points.

- Review project-owned Claude and Codex guidance, including untracked files; preserve permission restrictions.
- Keep README and AGENTS concise and route operational details to maintained docs.
- Verify links, the scoped diff and the no-TeamCity applicability; obtain independent review before landing.

Evidence: the fleet inventory records no TeamCity project; no repository CI configuration is tracked. The shared checkout retains untracked generated adapters for project skills retired in commit `6ff4c7a` and dangling GitNexus links retired in `ddd3b47`; preserve them until coordinated cleanup. The shared checkout also has local permission rules and recovery stashes. Review and delivery are pending.
