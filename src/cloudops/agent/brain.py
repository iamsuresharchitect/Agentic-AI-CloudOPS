"""The investigation loop: Amazon Nova on the Bedrock Converse API with read-only tools."""
from __future__ import annotations

import argparse
import copy
import json
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from pydantic import BaseModel, Field, ValidationError

from cloudops.actions.catalogue import CATALOGUE, validate_proposal
from cloudops.agent.prompts import build_system_prompt
from cloudops.config import Settings
from cloudops.models import AgentResult, Incident
from cloudops.tools.registry import TOOLS, ToolContext, ToolRefused, dispatch
from cloudops.tools.resolve import ResolveResult

MAX_INVALID_SUBMISSIONS = 2
FORCE_SUBMIT_TURNS = 2  # last N turns require submit_result
_STOP_GUARDS = {"max_tokens", "guardrail_intervened", "content_filtered"}
REMINDER = "Call submit_result with your findings now. Do not reply in plain text."


def budget_note(remaining: int) -> str:
    return (f"Budget: {remaining} turns left. If the cause is clear, call read_playbook for the matching playbook "
            f"(if not done yet) and then call submit_result. Do not start new lines of investigation.")


class Transcript(BaseModel):
    messages: list[dict] = Field(default_factory=list)
    tool_calls: int = 0
    stop: str = ""
    usage: dict = Field(default_factory=lambda: {"inputTokens": 0, "outputTokens": 0})


class Brain(Protocol):
    def investigate(self, incident: Incident, resolved: ResolveResult, ctx: ToolContext,
                    prior: AgentResult | None = None, caller_reply: str | None = None
                    ) -> tuple[AgentResult, Transcript]: ...


# ---------- schemas ----------

def _inline(node, defs):
    if isinstance(node, dict):
        if "$ref" in node:
            return _inline(copy.deepcopy(defs[node["$ref"].rsplit("/", 1)[-1]]), defs)
        return {k: _inline(v, defs) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [_inline(v, defs) for v in node]
    return node


def submit_result_schema() -> dict:
    raw = AgentResult.model_json_schema()
    schema = _inline(raw, raw.get("$defs", {}))
    action = schema["properties"]["proposed_actions"]["items"]["properties"]["action_id"]
    action["enum"] = sorted(CATALOGUE)
    return schema


def _nova_schema(node):
    """Normalise JSON Schema for Nova: no type lists, no null in enums, no titles."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k == "title":
                continue
            if k == "type" and isinstance(v, list):
                v = next((t for t in v if t != "null"), "string")
            elif k == "enum":
                v = [e for e in v if e is not None]
            elif k == "anyOf":
                opts = [o for o in v if o.get("type") != "null"]
                if len(opts) == 1:
                    out.update(_nova_schema(opts[0]))
                    continue
                v = opts
            out[k] = _nova_schema(v)
        return out
    if isinstance(node, list):
        return [_nova_schema(v) for v in node]
    return node


def _tool_specs() -> list[dict]:
    specs = [{"toolSpec": {"name": t["name"], "description": t["description"],
                           "inputSchema": {"json": _nova_schema(t["input_schema"])}}} for t in TOOLS]
    specs.append({"toolSpec": {
        "name": "submit_result",
        "description": "Submit your final findings. Call exactly once, at the end.",
        "inputSchema": {"json": _nova_schema(submit_result_schema())}}})
    return specs


# ---------- prompts ----------

def initial_message(incident: Incident, resolved: ResolveResult, prior: AgentResult | None,
                    caller_reply: str | None, sweep: list | None = None) -> str:
    parts = [
        "Investigate this incident.",
        "<ticket>\n" + json.dumps({
            "number": incident.number, "short_description": incident.short_description,
            "description": incident.description, "application": incident.application,
            "environment": incident.environment.value if incident.environment else None}, ensure_ascii=False)
        + "\n</ticket>",
        "Resources already found from the ticket (may be empty):\n<tool_output name=\"resolve_resources\">\n"
        + resolved.model_dump_json() + "\n</tool_output>",
    ]
    if sweep:
        parts.append("Health sweep (deterministic checks already run on these resources; start from any problem "
                     "here):\n<tool_output name=\"health_sweep\">\n"
                     + json.dumps([x.model_dump() for x in sweep], ensure_ascii=False) + "\n</tool_output>")
    if prior is not None:
        parts.append("Your earlier findings on this incident (state may have changed since):\n"
                     + prior.model_dump_json())
    if caller_reply:
        parts.append("The caller replied to your question:\n<ticket>\n" + caller_reply + "\n</ticket>")
    return "\n\n".join(parts)


def guard_result(reason: str, incident: Incident) -> AgentResult:
    return AgentResult(
        summary=f"The agent could not complete the investigation of {incident.number}.",
        environment=incident.environment, confidence="low", outcome="cannot_fix",
        root_cause="Not determined: the automated investigation did not finish.",
        justification_category="root_cause_unknown",
        justification=f"The agent could not finish the investigation because {reason}.",
        next_steps=["TechOPS to investigate manually; the investigation transcript is attached to the ticket."])


def parse_submission(data: dict, ctx: ToolContext) -> AgentResult:
    result = AgentResult.model_validate(data)
    problems = [f"{x.check} on {x.resource_arn.rsplit('/', 1)[-1]}: {x.evidence}" for x in ctx.sweep
                if x.result == "problem"]
    if result.outcome.value == "no_issue_found" and problems:
        raise ValueError("the health sweep found problems, so no_issue_found is not allowed: " + "; ".join(problems)
                         + ". Propose a catalogue fix or use cannot_fix with a justification.")
    for a in result.proposed_actions:
        if a.target.account_id not in ctx.allowed_accounts:
            raise ValueError(f"target account {a.target.account_id} is not allowed for this incident")
        validate_proposal(a, ctx.settings)
    return result


# ---------- Nova ----------

class NovaBrain:
    def __init__(self, settings: Settings, client=None):
        self.settings = settings
        self.client = client or boto3.client(
            "bedrock-runtime", region_name=settings.bedrock_region,
            config=Config(retries={"mode": "adaptive", "max_attempts": 6}, read_timeout=300))
        self._system = build_system_prompt(settings)

    def _request(self, messages: list[dict], force_submit: bool = False) -> dict:
        system = [{"text": self._system}]
        if self.settings.prompt_cache:
            system.append({"cachePoint": {"type": "default"}})
        return self.client.converse(
            modelId=self.settings.model_id, system=system, messages=messages,
            # On the final turns, require submit_result so a wandering model still hands in what it found.
            toolConfig={"tools": _tool_specs(),
                        "toolChoice": {"tool": {"name": "submit_result"}} if force_submit else {"auto": {}}},
            inferenceConfig={"maxTokens": 8000, "temperature": 0})

    def investigate(self, incident, resolved, ctx, prior=None, caller_reply=None):
        t = Transcript()
        messages = [{"role": "user", "content": [{"text": initial_message(incident, resolved, prior, caller_reply,
                                                                           ctx.sweep)}]}]
        t.messages = messages
        invalid, reminded = 0, False

        def done(result: AgentResult, stop: str):
            t.stop = stop
            return result, t

        for turn in range(1, self.settings.max_agent_turns + 1):
            try:
                resp = self._request(messages, force_submit=self.settings.max_agent_turns - turn < FORCE_SUBMIT_TURNS)
            except ClientError as e:
                code = e.response["Error"]["Code"]
                return done(guard_result(f"Bedrock call failed: {code}", incident), f"error:{code}")
            for k in ("inputTokens", "outputTokens"):
                t.usage[k] += resp.get("usage", {}).get(k, 0)
            msg = resp["output"]["message"]
            messages.append(msg)
            stop = resp["stopReason"]
            uses = [b["toolUse"] for b in msg.get("content", []) if "toolUse" in b]
            if uses:
                results, submitted = [], None
                for u in uses:
                    if u["name"] == "submit_result":
                        try:
                            submitted = parse_submission(u["input"], ctx)
                            text, status = "accepted", "success"
                        except (ValidationError, ValueError) as e:
                            invalid += 1
                            text, status = f"submission rejected, fix and resubmit: {e}", "error"
                    else:
                        t.tool_calls += 1
                        try:
                            text, status = dispatch(u["name"], u.get("input") or {}, ctx), "success"
                        except ToolRefused as e:
                            text, status = f"refused: {e}", "error"
                    results.append({"toolResult": {"toolUseId": u["toolUseId"], "content": [{"text": text}],
                                                   "status": status}})
                if submitted is not None:
                    return done(submitted, "submitted")
                if invalid > MAX_INVALID_SUBMISSIONS:
                    return done(guard_result("the agent produced invalid findings three times", incident),
                                "invalid_submissions")
                remaining = self.settings.max_agent_turns - turn
                if remaining <= max(2, self.settings.max_agent_turns // 3):
                    results.append({"text": budget_note(remaining)})
                messages.append({"role": "user", "content": results})
                continue
            if stop in _STOP_GUARDS:
                return done(guard_result(f"model stopped with {stop} before submitting findings", incident), stop)
            if reminded:
                return done(guard_result("the agent did not submit findings after a reminder", incident), "no_submit")
            reminded = True
            messages.append({"role": "user", "content": [{"text": REMINDER}]})
        return done(guard_result(f"turn limit of {self.settings.max_agent_turns} reached without findings", incident),
                    "turn_limit")


# ---------- scripted (tests / demos) ----------

class ScriptedBrain:
    def __init__(self, steps: list[tuple[str, dict]], result: AgentResult):
        self.steps, self.result = steps, result

    def investigate(self, incident, resolved, ctx, prior=None, caller_reply=None):
        t = Transcript(stop="scripted")
        for name, args in self.steps:
            t.tool_calls += 1
            t.messages.append({"tool": name, "args": args, "output": dispatch(name, args, ctx)})
        return self.result, t


def _smoke() -> int:
    from cloudops.config import load_settings
    s = load_settings()
    client = boto3.client("bedrock-runtime", region_name=s.bedrock_region)
    resp = client.converse(
        modelId=s.model_id,
        messages=[{"role": "user", "content": [{"text": "Call the ping tool with ok=true."}]}],
        toolConfig={"tools": [{"toolSpec": {"name": "ping", "description": "Health check.", "inputSchema": {
            "json": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}}}}],
            "toolChoice": {"auto": {}}},
        inferenceConfig={"maxTokens": 200, "temperature": 0})
    used = any("toolUse" in b for b in resp["output"]["message"]["content"])
    print(f"model={s.model_id} region={s.bedrock_region} toolUse={'yes' if used else 'no'}")
    return 0 if used else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true", help="one tiny Converse call to confirm model access")
    if ap.parse_args().smoke:
        raise SystemExit(_smoke())
