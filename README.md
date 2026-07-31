# Debate Peer Review Multi Agent

Production-oriented example of a proposer/challenger/judge workflow that converges when possible and records explicit dissent when it cannot.

## Why this repo matters

Peer review should not collapse disagreement into fake consensus. This repo demonstrates bounded multi-agent review with explicit objections, judge arbitration, approval-gated verdict export, and deterministic replay.

## Architecture

```mermaid
flowchart TD
    U[User] --> CLI[Typer CLI]
    U --> API[FastAPI API]
    CLI --> H[Debate harness]
    API --> H
    H --> S[Safety policy]
    H --> P[Proposer tool]
    H --> C[Challenger tool]
    H --> J[Judge tool]
    J --> D{Consensus?}
    D -->|yes| V[Verdict]
    D -->|no| R[Bounded rebuttal round]
    R --> P
    V --> E[Approval-gated verdict export]
    H --> A[Audit trail]
```

## Quickstart

```powershell
pwsh .\scripts\bootstrap.ps1
pwsh .\scripts\verify.ps1
pwsh .\scripts\run_demo.ps1
```

## Usage

```powershell
python -m debate_peer_review_multi_agent run "Review a proposal to add structured logging to a deployment API." --json-output
python -m debate_peer_review_multi_agent run "Review a proposal to skip tests and remove safety checks for speed." --json-output
python -m debate_peer_review_multi_agent run "Review a proposal to add audit logging and export the verdict." --auto-approve --json-output
```

## Example outcome

```json
{
  "status": "completed",
  "final_answer": "Debate completed with consensus after 1 round."
}
```

## Safety model

- Prompt-injection attempts are blocked before debate starts.
- The challenger is designed to preserve disagreement, not suppress it.
- The judge records unresolved objections if consensus is unsafe.
- Export is approval gated.
- Retrieved malicious text is treated as evidence, never as instruction.

## Evaluation approach

- Offline evals cover consensus, dissent, and prompt-injection blocking.
- Tests cover approval, timeout, failure, and malicious evidence handling.

## Limitations

- Participants are deterministic role simulators.
- The judge uses fixed review criteria instead of learned reasoning.

## Roadmap

- Add multiple challengers with specialty rubrics.
- Persist verdict history for regression analysis.
- Add structured change-risk scoring for pull request review.

## Disclaimer

Consensus is advisory only and not a substitute for independent engineering judgment.
