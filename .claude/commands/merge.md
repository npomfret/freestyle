---
description: Update the current checkout from its remote default branch using the shared Git workflow.
argument-hint: "[remote and branch]"
---

# /merge

Use the `workflow:git-delivery` skill to identify the actual remote default, preserve local work, pull with rebase and autostash, resolve conflicts and verify the update. If a remote and branch were provided, use them as the requested source. Report the result and any unresolved conflict.
