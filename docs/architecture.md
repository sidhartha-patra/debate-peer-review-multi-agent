# Architecture

- **Proposer** drafts the strongest charitable case.
- **Challenger** hunts for regressions, missing tests, and safety gaps.
- **Judge** decides whether the objections were resolved.
- **Rebuttal loop** is bounded to prevent infinite debate.
- **Verdict export** writes to `runtime-output` only after approval.
