from __future__ import annotations

from collections.abc import Iterable

from .models import ModelDecision, StepRecord, ToolCapability


class FakeDeterministicModel:
    def next_decision(
        self,
        prompt: str,
        steps: list[StepRecord],
        capabilities: Iterable[ToolCapability],
    ) -> ModelDecision:
        if not steps:
            return ModelDecision(
                kind="tool",
                rationale="start with a charitable proposal",
                tool_name="proposer",
                arguments={"proposal": prompt, "revision": 0},
            )
        order = [step.tool_name for step in steps]
        if order[-1] == "proposer":
            return ModelDecision(
                kind="tool",
                rationale="challenge the initial proposal",
                tool_name="challenger",
                arguments={"proposal": prompt, "revision": 0},
            )
        if order[-1] == "challenger":
            return ModelDecision(
                kind="tool",
                rationale="ask the judge for a verdict",
                tool_name="judge",
                arguments={"proposal": prompt},
            )
        return ModelDecision(kind="final", rationale="debate round complete", final_answer="round complete")

    def should_continue(self, unresolved_count: int, round_index: int, max_rounds: int) -> bool:
        return unresolved_count > 0 and round_index < max_rounds
