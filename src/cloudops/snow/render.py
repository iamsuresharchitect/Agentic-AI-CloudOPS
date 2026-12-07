"""Plain-text work notes. Every note starts with [CloudOps Agent]."""
from __future__ import annotations

from cloudops.actions.catalogue import ExecutionResult, VerifyResult, get_action
from cloudops.models import AgentResult
from cloudops.tools.resolve import ResolveResult

HEAD = "[CloudOps Agent]"
_OUTCOME = {"fix_proposed": "Fix proposed (awaiting TechOPS approval)", "cannot_fix": "Cannot fix automatically",
            "needs_info": "Needs information from the caller", "no_issue_found": "No infrastructure issue found"}


def _res(r) -> str:
    return f"{r.arn}" + (f" ({r.name})" if r.name else "")


def findings(result: AgentResult, resolved: ResolveResult, transcript_key: str, sweep: list | None = None) -> str:
    lines = [f"{HEAD} Investigation findings", f"Summary: {result.summary}",
             f"Environment: {result.environment.value if result.environment else 'unknown'}"]
    if result.resources:
        lines.append("Resources:")
        lines += [f"  - {_res(r)}" for r in result.resources]
    if resolved.untagged:
        lines.append("Untagged resources found (please add Application and Environment tags):")
        lines += [f"  - {a}" for a in resolved.untagged]
    if sweep:
        lines.append("Health sweep (automatic checks):")
        lines += [f"  - [{x.result.upper()}] {x.check} on {x.resource_arn.rsplit('/', 1)[-1]}: {x.evidence}"
                  for x in sweep]
    if result.checks:
        lines.append("Checks:")
        lines += [f"  - [{c.result.upper()}] {c.name}: {c.evidence}" for c in result.checks]
    if result.root_cause:
        lines.append(f"Root cause: {result.root_cause} (confidence: {result.confidence.value})")
    lines.append(f"Outcome: {_OUTCOME[result.outcome.value]}")
    lines.append(f"Full investigation transcript: {transcript_key}")
    return "\n".join(lines)


def proposal(result: AgentResult, proposal_id: str) -> str:
    lines = [f"{HEAD} Proposed fix {proposal_id} — nothing will change until a TechOPS Server Engineer Team member "
             f"clicks 'Approve fix' on this incident."]
    for i, a in enumerate(result.proposed_actions, 1):
        spec = get_action(a.action_id)
        lines += [f"{i}. {a.action_id} on {_res(a.target)} [{a.target.account_id} / {a.target.region}]",
                  f"   Parameters: {a.params or 'none'}", f"   Risk: {spec.risk}", f"   Impact: {spec.impact}",
                  f"   Rollback: {spec.rollback}"]
    lines.append("Approval expires after 4 hours; after that the agent re-checks before asking again.")
    return "\n".join(lines)


def handover(result: AgentResult | None, reason: str) -> str:
    lines = [f"{HEAD} Handing over to TechOPS Server Engineer Team", f"Reason: {reason}"]
    if result is not None:
        if result.justification_category:
            lines.append(f"Category: {result.justification_category.value}")
        if result.justification:
            lines.append(f"Justification: {result.justification}")
        if result.root_cause:
            lines.append(f"Likely root cause: {result.root_cause} (confidence: {result.confidence.value})")
        if result.next_steps:
            lines.append("Recommended next steps:")
            lines += [f"  - {s}" for s in result.next_steps]
    lines.append("If the situation changes, a TechOPS engineer can click Re-investigate on this incident "
                 "for a fresh investigation (comments do not restart the agent).")
    return "\n".join(lines)


def execution(action_id: str, exec_result: ExecutionResult, verify_result: VerifyResult | None) -> str:
    ok = exec_result.ok and verify_result is not None and verify_result.ok
    lines = [f"{HEAD} Executed {action_id}: {'SUCCEEDED' if ok else 'FAILED'}",
             f"Execution: {exec_result.detail}",
             f"AWS request ids: {', '.join(exec_result.request_ids) or 'none'}"]
    if verify_result is not None:
        lines.append(f"Verification: {'passed' if verify_result.ok else 'failed'} — {verify_result.evidence}")
    return "\n".join(lines)
