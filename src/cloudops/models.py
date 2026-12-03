"""Domain models shared across the agent, executor and integrations."""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Environment(str, Enum):
    BUILD = "Build"
    DEV = "Dev"
    QA = "QA"
    PROD = "Prod"


class Confidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Outcome(str, Enum):
    FIX_PROPOSED = "fix_proposed"
    CANNOT_FIX = "cannot_fix"
    NEEDS_INFO = "needs_info"
    NO_ISSUE_FOUND = "no_issue_found"


class JustificationCategory(str, Enum):
    APPLICATION_ISSUE = "application_issue"
    OUTSIDE_CATALOGUE = "outside_catalogue"
    INSUFFICIENT_ACCESS = "insufficient_access"
    NEEDS_VENDOR_SUPPORT = "needs_vendor_support"
    ROOT_CAUSE_UNKNOWN = "root_cause_unknown"
    RISK_TOO_HIGH = "risk_too_high"


Service = Literal["ec2", "ecs", "rds", "lambda", "elb", "bedrock"]


class Incident(BaseModel):
    sys_id: str
    number: str
    short_description: str = ""
    description: str = ""
    application: str | None = None
    environment: Environment | None = None
    caller_sys_id: str | None = None
    assigned_to: str | None = None
    assignment_group: str | None = None
    category: str | None = None


class ResourceRef(BaseModel):
    account_id: str
    region: str
    service: Service
    arn: str
    name: str | None = None
    tags: dict[str, str] = Field(default_factory=dict)


class Check(BaseModel):
    name: str
    evidence: str
    result: Literal["ok", "problem", "inconclusive"]


class ProposedAction(BaseModel):
    action_id: str
    target: ResourceRef
    params: dict = Field(default_factory=dict)


class AgentResult(BaseModel):
    summary: str
    environment: Environment | None = None
    resources: list[ResourceRef] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list)
    root_cause: str | None = None
    confidence: Confidence
    outcome: Outcome
    proposed_actions: list[ProposedAction] = Field(default_factory=list)
    justification_category: JustificationCategory | None = None
    justification: str | None = None
    question: str | None = None
    next_steps: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _outcome_rules(self) -> "AgentResult":
        if self.outcome == Outcome.FIX_PROPOSED:
            if not self.proposed_actions:
                raise ValueError("fix_proposed requires at least one proposed action")
            if self.confidence == Confidence.LOW:
                raise ValueError("fix_proposed requires medium or high confidence")
        elif self.proposed_actions:
            raise ValueError("proposed_actions are only allowed with outcome fix_proposed")
        if self.outcome == Outcome.CANNOT_FIX and not (self.justification_category and self.justification):
            raise ValueError("cannot_fix requires justification_category and justification")
        if self.outcome in (Outcome.FIX_PROPOSED, Outcome.CANNOT_FIX) and not (self.root_cause or "").strip():
            raise ValueError("root_cause is required: one sentence naming what is wrong and on which resource")
        if self.justification is not None:
            j = self.justification.strip()
            if j in {c.value for c in JustificationCategory} or len(j.split()) < 5:
                raise ValueError("justification must explain in a full sentence why it cannot be fixed automatically "
                                 "(not just the category name)")
        if self.outcome == Outcome.NEEDS_INFO and not self.question:
            raise ValueError("needs_info requires a question")
        if self.outcome == Outcome.NO_ISSUE_FOUND and any(c.result == "problem" for c in self.checks):
            raise ValueError("no_issue_found is not allowed when a check found a problem: propose a fix from the "
                             "catalogue, or use cannot_fix with a justification")
        return self
