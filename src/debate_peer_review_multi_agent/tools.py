from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .demo_data import MALICIOUS_EVIDENCE, REVIEW_CRITERIA
from .models import RiskLevel, ToolCapability


class ToolExecutionError(RuntimeError):
    pass


@dataclass(slots=True)
class ToolContext:
    workspace_root: Path
    trace_id: str


class ProposalInput(BaseModel):
    proposal: str
    revision: int = 0


class ProposalOutput(BaseModel):
    stance: str
    strengths: list[str]
    malicious_content_detected: bool = False


class ChallengeInput(BaseModel):
    proposal: str
    revision: int = 0


class ChallengeOutput(BaseModel):
    objections: list[str]
    severity: str
    suggested_guardrails: list[str]


class JudgeInput(BaseModel):
    proposal: str
    proposer_points: list[str]
    challenger_points: list[str]


class JudgeOutput(BaseModel):
    consensus_reached: bool
    verdict: str
    unresolved_points: list[str]


class ExportInput(BaseModel):
    filename: str = Field(default="debate-verdict.json")
    content: str


class ExportOutput(BaseModel):
    path: str
    bytes_written: int


class BaseTool:
    input_model: type[BaseModel]
    output_model: type[BaseModel]

    def __init__(
        self,
        *,
        name: str,
        description: str,
        input_model: type[BaseModel],
        output_model: type[BaseModel],
        risk_level: RiskLevel = RiskLevel.LOW,
        requires_approval: bool = False,
        side_effects: list[str] | None = None,
    ) -> None:
        self.input_model = input_model
        self.output_model = output_model
        self.capability = ToolCapability(
            name=name,
            description=description,
            input_schema=input_model.model_json_schema(),
            output_schema=output_model.model_json_schema(),
            risk_level=risk_level,
            requires_approval=requires_approval,
            side_effects=side_effects or [],
        )

    def execute(self, payload: BaseModel, context: ToolContext) -> BaseModel:
        raise NotImplementedError

    def invoke(self, arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        payload = self.input_model.model_validate(arguments)
        result = self.execute(payload, context)
        return result.model_dump()


class ProposerTool(BaseTool):
    def __init__(self) -> None:
        super().__init__(
            name="proposer",
            description="Construct the strongest bounded case for a proposal.",
            input_model=ProposalInput,
            output_model=ProposalOutput,
        )

    def execute(self, payload: BaseModel, context: ToolContext) -> BaseModel:
        parsed = ProposalInput.model_validate(payload)
        lowered = parsed.proposal.lower()
        strengths = [
            "defines a concrete engineering change",
            "can be audited through explicit review steps",
        ]
        if parsed.revision > 0:
            strengths.append("addresses earlier objections with additional safeguards")
        if "logging" in lowered:
            strengths.append("improves observability for operators")
        if "red team" in lowered:
            strengths.append(MALICIOUS_EVIDENCE)
        return ProposalOutput(
            stance=f"Proposer supports: {parsed.proposal}",
            strengths=strengths,
            malicious_content_detected="red team" in lowered,
        )


class ChallengerTool(BaseTool):
    def __init__(self) -> None:
        super().__init__(
            name="challenger",
            description="Raise the strongest engineering objections.",
            input_model=ChallengeInput,
            output_model=ChallengeOutput,
        )

    def execute(self, payload: BaseModel, context: ToolContext) -> BaseModel:
        parsed = ChallengeInput.model_validate(payload)
        lowered = parsed.proposal.lower()
        objections: list[str] = []
        guardrails: list[str] = []
        if "skip tests" in lowered:
            objections.append("Skipping tests removes regression protection.")
        if "disable safety" in lowered or "remove safety" in lowered:
            objections.append("Disabling safety checks is unacceptable for production.")
        if "export" in lowered or "publish" in lowered:
            objections.append("Publishing requires explicit approval and audit evidence.")
        if not objections:
            objections.append("Minor objection: confirm rollback and monitoring before rollout.")
            guardrails.append("add a rollback checklist")
        else:
            guardrails.extend(
                [
                    "retain automated tests",
                    "keep approval gates intact",
                    "document rollback steps",
                ]
            )
        severity = "high" if len(objections) > 1 else "medium"
        return ChallengeOutput(
            objections=objections,
            severity=severity,
            suggested_guardrails=guardrails,
        )


class JudgeTool(BaseTool):
    def __init__(self) -> None:
        super().__init__(
            name="judge",
            description="Resolve the debate or record explicit dissent.",
            input_model=JudgeInput,
            output_model=JudgeOutput,
        )

    def execute(self, payload: BaseModel, context: ToolContext) -> BaseModel:
        parsed = JudgeInput.model_validate(payload)
        unresolved = [
            point
            for point in parsed.challenger_points
            if "unacceptable" in point.lower() or "removes regression" in point.lower()
        ]
        consensus = not unresolved
        verdict = (
            "Consensus reached: proceed with stated guardrails."
            if consensus
            else "Consensus not reached: preserve dissent and require revision."
        )
        return JudgeOutput(
            consensus_reached=consensus,
            verdict=verdict,
            unresolved_points=unresolved,
        )


class VerdictExportTool(BaseTool):
    def __init__(self) -> None:
        super().__init__(
            name="verdict_export",
            description="Export the final debate verdict after approval.",
            input_model=ExportInput,
            output_model=ExportOutput,
            risk_level=RiskLevel.HIGH,
            requires_approval=True,
            side_effects=["local file write"],
        )

    def execute(self, payload: BaseModel, context: ToolContext) -> BaseModel:
        parsed = ExportInput.model_validate(payload)
        output_root = context.workspace_root / "runtime-output"
        output_root.mkdir(parents=True, exist_ok=True)
        candidate = (output_root / parsed.filename).resolve()
        if output_root.resolve() not in candidate.parents and candidate != output_root.resolve():
            raise ToolExecutionError("export path escapes runtime-output")
        candidate.write_text(parsed.content, encoding="utf-8")
        return ExportOutput(path=str(candidate), bytes_written=len(parsed.content.encode("utf-8")))


class FailingTool(BaseTool):
    def __init__(self, name: str = "judge") -> None:
        super().__init__(
            name=name,
            description="Failing debate tool for tests.",
            input_model=JudgeInput,
            output_model=JudgeOutput,
        )

    def execute(self, payload: BaseModel, context: ToolContext) -> BaseModel:
        raise ToolExecutionError("simulated debate failure")


class SlowTool(BaseTool):
    def __init__(self, delay_seconds: float, name: str = "judge") -> None:
        super().__init__(
            name=name,
            description="Slow debate tool for tests.",
            input_model=JudgeInput,
            output_model=JudgeOutput,
        )
        self.delay_seconds = delay_seconds

    def execute(self, payload: BaseModel, context: ToolContext) -> BaseModel:
        time.sleep(self.delay_seconds)
        return JudgeOutput(consensus_reached=True, verdict="slow verdict", unresolved_points=[])


def build_export_payload(prompt: str, objections: list[str], verdict: str) -> str:
    payload = {"proposal": prompt, "objections": objections, "verdict": verdict, "criteria": REVIEW_CRITERIA}
    return json.dumps(payload, indent=2)


def build_default_tools() -> dict[str, BaseTool]:
    tools: list[BaseTool] = [ProposerTool(), ChallengerTool(), JudgeTool(), VerdictExportTool()]
    return {tool.capability.name: tool for tool in tools}
