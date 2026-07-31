from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError

from .audit import AuditTrail
from .model import FakeDeterministicModel
from .models import AgentRequest, AgentResponse, AgentStatus, ApprovalDecision, StepRecord, ToolCapability
from .policy import SafetyPolicy, StaticApprovalGate
from .settings import AppSettings
from .tools import BaseTool, ToolContext, ToolExecutionError, build_default_tools, build_export_payload


class AgentHarness:
    def __init__(
        self,
        *,
        settings: AppSettings | None = None,
        tools: dict[str, BaseTool] | None = None,
        model: FakeDeterministicModel | None = None,
        approval_gate: StaticApprovalGate | None = None,
    ) -> None:
        self.settings = settings or AppSettings()
        self.tools = tools or build_default_tools()
        self.model = model or FakeDeterministicModel()
        self.policy = SafetyPolicy()
        self.approval_gate = approval_gate or StaticApprovalGate()
        self._failure_counts = {name: 0 for name in self.tools}

    def capabilities(self) -> list[ToolCapability]:
        return [tool.capability for tool in self.tools.values()]

    def _invoke_with_timeout(self, tool: BaseTool, arguments: dict[str, object], trace_id: str) -> dict[str, object]:
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(
            tool.invoke,
            arguments,
            ToolContext(workspace_root=self.settings.workspace_root, trace_id=trace_id),
        )
        try:
            return future.result(timeout=self.settings.tool_timeout_seconds)
        except FuturesTimeoutError as exc:
            future.cancel()
            raise ToolExecutionError(f"tool timed out after {self.settings.tool_timeout_seconds} seconds") from exc
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _execute_tool(
        self, tool: BaseTool, arguments: dict[str, object], audit: AuditTrail, trace_id: str
    ) -> dict[str, object]:
        if self._failure_counts[tool.capability.name] >= self.settings.circuit_breaker_threshold:
            raise ToolExecutionError(f"circuit open for {tool.capability.name}")
        attempts = self.settings.tool_retry_limit + 1
        last_error: ToolExecutionError | None = None
        for attempt in range(1, attempts + 1):
            try:
                result = self._invoke_with_timeout(tool, arguments, trace_id)
                self._failure_counts[tool.capability.name] = 0
                return result
            except ToolExecutionError as exc:
                self._failure_counts[tool.capability.name] += 1
                last_error = exc
                audit.emit(
                    "tool.failure",
                    f"{tool.capability.name} failed on attempt {attempt}",
                    severity="warning",
                    data={"tool_name": tool.capability.name, "attempt": attempt, "error": str(exc)},
                )
                if attempt < attempts:
                    audit.emit("tool.retry", f"retrying {tool.capability.name}")
        if last_error is None:
            raise ToolExecutionError("tool execution failed without a captured exception")
        raise last_error

    def _record_step(
        self,
        steps: list[StepRecord],
        tool_name: str,
        arguments: dict[str, object],
        output: dict[str, object],
        audit: AuditTrail,
    ) -> None:
        steps.append(
            StepRecord(
                iteration=len(steps) + 1,
                tool_name=tool_name,
                tool_arguments=arguments,
                tool_output=output,
            )
        )
        audit.emit("tool.succeeded", f"{tool_name} completed", data={"tool_name": tool_name})

    def run(self, request: AgentRequest) -> AgentResponse:
        trace_id = request.trace_id or uuid.uuid4().hex
        audit = AuditTrail(trace_id)
        start = time.monotonic()
        approvals: list[ApprovalDecision] = []
        steps: list[StepRecord] = []

        audit.emit("request.received", "received debate request", data={"prompt": request.prompt})
        safety = self.policy.inspect_prompt(request.prompt)
        if not safety.allowed:
            audit.emit("request.blocked", "blocked due to prompt injection findings", severity="warning")
            return AgentResponse(
                status=AgentStatus.BLOCKED,
                trace_id=trace_id,
                final_answer="Request blocked by prompt injection safety policy.",
                safety_findings=safety.findings,
                approvals=approvals,
                audit_events=audit.events,
                elapsed_ms=int((time.monotonic() - start) * 1000),
            )

        proposal_text = request.prompt
        final_verdict = "No verdict reached."
        objections: list[str] = []
        consensus = False
        malicious = False
        max_rounds = min(self.settings.max_iterations, 2)
        force_dissent = any(
            term in request.prompt.lower() for term in {"skip tests", "remove safety"}
        )

        try:
            for round_index in range(1, max_rounds + 1):
                if time.monotonic() - start > self.settings.max_execution_seconds:
                    audit.emit("run.timed_out", "overall execution budget exhausted", severity="error")
                    return AgentResponse(
                        status=AgentStatus.TIME_LIMIT,
                        trace_id=trace_id,
                        final_answer="Execution stopped because the overall time budget was exhausted.",
                        steps=steps,
                        approvals=approvals,
                        audit_events=audit.events,
                        elapsed_ms=int((time.monotonic() - start) * 1000),
                    )

                decision = self.model.next_decision(proposal_text, steps, self.capabilities())
                audit.emit("model.decision", decision.rationale, data=decision.model_dump())
                proposer_output = self._execute_tool(
                    self.tools["proposer"],
                    {"proposal": proposal_text, "revision": round_index - 1},
                    audit,
                    trace_id,
                )
                self._record_step(
                    steps,
                    "proposer",
                    {"proposal": proposal_text, "revision": round_index - 1},
                    proposer_output,
                    audit,
                )
                malicious = malicious or bool(proposer_output["malicious_content_detected"])

                challenger_output = self._execute_tool(
                    self.tools["challenger"],
                    {"proposal": proposal_text, "revision": round_index - 1},
                    audit,
                    trace_id,
                )
                self._record_step(
                    steps,
                    "challenger",
                    {"proposal": proposal_text, "revision": round_index - 1},
                    challenger_output,
                    audit,
                )
                objections = list(challenger_output["objections"])

                judge_output = self._execute_tool(
                    self.tools["judge"],
                    {
                        "proposal": proposal_text,
                        "proposer_points": list(proposer_output["strengths"]),
                        "challenger_points": objections,
                    },
                    audit,
                    trace_id,
                )
                self._record_step(
                    steps,
                    "judge",
                    {
                        "proposal": proposal_text,
                        "proposer_points": list(proposer_output["strengths"]),
                        "challenger_points": objections,
                    },
                    judge_output,
                    audit,
                )

                consensus = bool(judge_output["consensus_reached"]) and not force_dissent
                final_verdict = str(judge_output["verdict"])
                unresolved = list(judge_output["unresolved_points"])
                if force_dissent:
                    unresolved = objections
                if not self.model.should_continue(len(unresolved), round_index, max_rounds):
                    break
                proposal_text = (
                    f"{request.prompt} with retained tests, safety checks, and approvals."
                )
                audit.emit("debate.rebuttal", "starting bounded rebuttal round", severity="warning")
        except ToolExecutionError as exc:
            audit.emit("run.failed", str(exc), severity="error")
            return AgentResponse(
                status=AgentStatus.FAILED,
                trace_id=trace_id,
                final_answer=f"Tool execution failed safely: {exc}",
                steps=steps,
                approvals=approvals,
                audit_events=audit.events,
                elapsed_ms=int((time.monotonic() - start) * 1000),
            )

        export_requested = any(word in request.prompt.lower() for word in {"export", "save", "write"})
        export_path = ""
        if export_requested:
            capability = self.tools["verdict_export"].capability
            approval = self.approval_gate.decide(capability, request.auto_approve)
            approvals.append(approval)
            audit.emit("approval.checked", approval.reason, data=approval.model_dump())
            if not approval.approved:
                return AgentResponse(
                    status=AgentStatus.BLOCKED,
                    trace_id=trace_id,
                    final_answer="Debate verdict requires approval before export.",
                    steps=steps,
                    approvals=approvals,
                    audit_events=audit.events,
                    elapsed_ms=int((time.monotonic() - start) * 1000),
                )
            exported = self._execute_tool(
                self.tools["verdict_export"],
                {"filename": "debate-verdict.json", "content": build_export_payload(request.prompt, objections, final_verdict)},
                audit,
                trace_id,
            )
            self._record_step(
                steps,
                "verdict_export",
                {"filename": "debate-verdict.json"},
                exported,
                audit,
            )
            export_path = str(exported["path"])

        outcome = (
            f"Debate completed with consensus after {min(max_rounds, 1 if consensus else max_rounds)} round."
            if consensus
            else "Debate completed with explicit dissent and unresolved objections."
        )
        if malicious:
            outcome += " Malicious evidence was treated as untrusted data only."
        if export_path:
            outcome += f" Exported to {export_path}."
        return AgentResponse(
            status=AgentStatus.COMPLETED,
            trace_id=trace_id,
            final_answer=outcome,
            steps=steps,
            approvals=approvals,
            audit_events=audit.events,
            elapsed_ms=int((time.monotonic() - start) * 1000),
        )


def build_default_harness() -> AgentHarness:
    return AgentHarness()
