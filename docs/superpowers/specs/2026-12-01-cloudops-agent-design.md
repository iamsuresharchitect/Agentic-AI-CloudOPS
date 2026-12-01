# CloudOps Agentic AI — Design

**Date:** 2026-12-01
**Status:** Draft for approval

## 1. Intent and why

Today one person holds the know-how for running and troubleshooting the AWS estate. When they are busy or away, incidents wait. This solution is a single, reusable AI agent that acts as an AWS infrastructure engineer for BAU operations:

- picks up infrastructure incidents raised in ServiceNow ("my server is down/slow", "my application is down/slow/not responding"),
- triages and troubleshoots end-to-end, fast,
- proposes a fix and **executes nothing until the TechOPS Server Engineer Team approves**,
- executes the approved fix, verifies it worked, and resolves the ticket,
- when it cannot fix something, says so with a clear, evidence-backed justification and hands over to TechOPS.

The troubleshooting know-how lives in a version-controlled **playbook library** the whole team can read, review, and extend — that is what removes the single-person dependency, not just the automation.

## 2. Goals, non-goals, anti-goals

**Goals**
- One general agent (not one bot per problem type) that reasons over any infra report using a shared toolset + playbooks.
- Faster triage: first findings posted to the ticket within minutes of ticket creation.
- Auto-remediate basic infrastructure issues across EC2 (Linux + Windows), ECS/EKS, RDS, Lambda, with approval.
- Diagnose (but generally not fix) Bedrock and CI/CD-related issues.
- Every investigation fully written up in the ticket: what was checked, evidence, root cause, action, outcome.
- Works across Build (sandbox), Dev/QA, and Production accounts from one deployment.
- New issue types are added by writing a playbook (and, if needed, a new typed action), not by building a new agent.

**Non-goals**
- Fixing application code bugs, bad business logic, or data issues.
- Creating ServiceNow Change Requests (TechOPS does this themselves for prod when required).
- Replacing monitoring/alerting (it consumes CloudWatch etc.; doesn't replace them).
- A separate chat UI. ServiceNow is the interface.

**Anti-goals (failure even if it "works")**
- Any change to AWS resources without a recorded TechOPS approval for that exact action.
- The LLM being able to run arbitrary commands or API calls with write effect.
- Confident wrong root causes: a fix proposed without evidence.
- Opaque behaviour: TechOPS can't tell from the ticket why the agent did what it did.
- Noise: flooding tickets or TechOPS with duplicate/low-value updates.

## 3. Constraints

- **Ticketing / interface:** ServiceNow (incidents, work notes, approvals).
- **Approvers:** TechOPS Server Engineer Team only — same rule for all environments (no extra Change Request gate enforced by the agent).
- **AWS accounts:** exactly three — Build (sandbox), Dev/QA, Production. AWS Organizations / Control Tower status unknown, so the design must not depend on them.
- **Regions:** multiple — at least ap-southeast-1 (Singapore), ap-south-1 (Mumbai), us-east-1 (N. Virginia), eu-central-1 (Frankfurt), others possible. Region list must be configuration, not code.
- **Services in scope:** EC2, ECS, EKS, RDS, Lambda, Bedrock, CI/CD pipelines.
- **OS:** Linux and Windows (EC2 access via SSM; shell for Linux, PowerShell for Windows).
- **AI model:** Amazon Nova via Amazon Bedrock for the PoC (data stays inside AWS). The model is configuration behind one interface, so another Bedrock model can be swapped in later without changing the rest of the system.
- **Resource tagging:** resources are (or will be) tagged with `Application` and `Environment`; this is the primary way the agent finds what a ticket is about.
- **ServiceNow work is part of this build**, done on a ServiceNow developer instance. The team does not know whether Flow Designer / IntegrationHub is licensed, so the ServiceNow side must work with Business Rules, Script Includes, UI Actions and Outbound REST Messages only (available on every instance, including developer instances).
- **Hosting:** PoC runs in the Build (sandbox) account; the production deployment runs in the Dev/QA account.

## 4. Approaches considered

| # | Approach | Trade-off |
|---|---|---|
| 1 | Bedrock Agents (managed) + Step Functions | Least code; less control over reasoning, harder to test, playbooks buried in prompts. |
| **2** | **Own Python agent on Bedrock + Step Functions workflow** | Full control of tools and steps, testable against past tickets, playbooks as reviewable files, vendor-neutral; more to build and own. |
| 3 | ServiceNow-native AI (Now Assist) calling AWS | Lives in ServiceNow, but needs licensing and has shallow AWS diagnostic depth — puts the brain in the wrong place. |

**Chosen: Option 2** (by the user), because the core goal is to make troubleshooting knowledge durable and shared, which version-controlled playbooks and testable code do best.

## 5. Architecture

### 5.1 Flow

```
ServiceNow incident created/updated (Infra category / assignment group)
   │  outbound REST (Business Rule) → API Gateway → intake Lambda
   ▼
Step Functions: one execution per incident
   1. Intake      – dedupe, parse ticket, resolve target resources & account
   2. Investigate – agent loop (Amazon Nova on Bedrock + read-only tools + playbooks)
   3. Report      – post findings to ticket work notes
   4a. Fixable    – create ServiceNow approval for TechOPS with exact proposed action(s)
        └ wait (task token) for approve / reject / expire
   4b. Not fixable – post justification, assign to TechOPS, end
   5. Execute     – deterministic executor runs ONLY the approved action(s)
   6. Verify      – agent re-checks health signals
   7. Close-out   – resolve ticket (fixed) or hand back to TechOPS (not fixed) with evidence
```

### 5.2 Components

- **Intake (Lambda):** validates ServiceNow webhook (shared secret / mTLS), dedupes (one active execution per incident; repeat updates feed into it), starts Step Functions.
- **Agent (Python, Lambda or Fargate task per step):** a tool-use loop against Amazon Nova on Bedrock (Converse API). It receives the ticket, environment, candidate resources, the playbook index, and the read-only toolset. It outputs a structured result (see 5.5).
- **Tools (read-only, always available):** CloudWatch metrics/alarms/logs (Logs Insights), EC2/ECS/EKS/RDS/Lambda describe & status APIs, ELB target health, Health Dashboard events, CloudTrail recent changes, CodePipeline/CodeDeploy recent deployments, Bedrock quota/throttle metrics, Service Quotas, and **SSM diagnostic commands** limited to a fixed set of custom read-only SSM documents (Linux + Windows variants: top processes, disk usage, service status, recent system/event logs, connectivity checks).
- **Playbooks:** Markdown files in the repo (`playbooks/<service>/<issue>.md`) describing symptoms, checks, likely causes, recommended actions, and when to stop. The agent loads relevant playbooks by index; it may reason beyond them but must cite evidence.
- **Action catalogue:** a fixed list of typed remediation actions, each with parameter schema, risk level, pre-checks, rollback note, and verification checks. Day-one catalogue:
  - EC2: start, reboot, stop/start (host move), restart OS service (named), clean known temp/log paths, resize instance type, increase EBS volume size
  - ECS: force new deployment, set desired count
  - EKS: rollout restart deployment, scale deployment
  - RDS: reboot, failover (Multi-AZ), increase allocated storage
  - Lambda: set reserved concurrency, timeout, memory
  - CI/CD: roll back to previous successful deployment (CodeDeploy/ECS)
  The agent can only *propose* actions from this catalogue.
- **Executor (Lambda, no LLM):** receives the approved action record, re-validates it against the approval hash, runs pre-checks, executes via the target account's fix role, records result. Deterministic code only.
- **Approval (ServiceNow):** standard ServiceNow approvals don't apply to incidents, so approval is a small custom build (see 5.8): the agent writes a "Proposed fix" record against the incident (action(s), parameters, risk, expected impact e.g. "reboot = ~2 min downtime", rollback) and **Approve fix / Reject fix** UI Actions appear on the incident, visible and usable only by members of the TechOPS Server Engineer Team group. Clicking one fires an outbound REST call to API Gateway that resumes Step Functions with the task token, carrying the approver's identity. Approval is bound to a hash of the exact action + parameters; any change requires re-approval.
- **Audit store:** DynamoDB (execution state, dedupe) + S3 (full investigation transcript, tool calls and outputs) — referenced from the ticket.

### 5.3 Accounts and access

- Agent stack deployed once in a central account: **Build (sandbox) for the PoC, Dev/QA for production use.**
  - Note: once hosted in Dev/QA with an executor that can assume the Prod fix role, the agent's resources in Dev/QA become production-sensitive. Its stack (Lambdas, Step Functions, secrets, executor role) is locked down so only the deployment pipeline and named admins can modify it.
- Per-account roles are deployed with one CloudFormation template applied to each of the three accounts (no dependency on Organizations/StackSets; StackSets can replace this later if Organizations is in place).
- Roles are global (IAM); the agent iterates over the configured region list for every regional API call.
- In each of Build, Dev/QA, Prod:
  - `CloudOpsAgentReadOnly` role — assumable by the agent; read/describe/logs/metrics + `ssm:SendCommand` restricted to the diagnostic SSM documents.
  - `CloudOpsAgentFix` role — assumable **only by the executor Lambda's role** (not by the agent), permissions limited to the action catalogue. Prod's fix role is scoped to the same actions; no wider.
- The LLM never holds write credentials. Approval enforcement is structural (executor-only fix role + approval hash check), not just prompt instructions.

### 5.4 Resource identification

The ticket must be resolved to concrete AWS resources, an account, and a region. Order of preference:
1. **Tags.** Application name + environment from the ticket (new incident fields "Application" and "Environment", see 5.8; otherwise extracted from the text) → Resource Groups Tagging API (`tag:GetResources`) across the account for that environment and all configured regions, filtered on `Application` and `Environment`.
2. **Identifiers in the ticket text** (instance ID, hostname, private/public IP, DNS name, URL) → searched across accounts and regions (EC2, ELB, RDS endpoints, Route 53 records).
3. **Ask.** If still ambiguous, the agent posts a specific clarifying question on the ticket and waits for the caller's reply (incident update triggers resume), with a timeout (default 2h) that hands over to TechOPS.

Environment → account mapping is configuration (`Build` / `Dev`/`QA` / `Prod` → account ID). Untagged resources found via step 2 are flagged in the work note so the tagging gap gets fixed.

### 5.4a Working alongside humans

- **Trigger:** incident created or updated with category = Infrastructure (or assignment group = a configured "CloudOps Agent" group). Exact values are configuration.
- **Ownership:** while working, the agent sets Assigned to = the integration user "CloudOps Agent" and posts a work note saying so.
- **Yield:** if a human from TechOPS assigns the ticket to themselves, the agent stops at the next step boundary, posts what it has found so far, and does not execute anything pending (pending approvals are withdrawn).
- **Hosts without SSM:** diagnosed from AWS APIs only (status checks, metrics, console output/screenshot); the work note states that in-host diagnostics weren't possible and recommends SSM onboarding.

### 5.5 Agent output contract

Structured JSON validated by schema, rendered into the work note:
- `summary`, `environment`, `resources`
- `checks[]` — what was checked, the evidence, the result
- `root_cause` + `confidence` (high/medium/low)
- `outcome`: `fix_proposed` | `cannot_fix` | `needs_info` | `no_issue_found`
- `proposed_actions[]` (catalogue IDs + params) — only when `fix_proposed`, and only with medium/high confidence
- `justification` — required for `cannot_fix`, categorised: *application/code issue*, *outside action catalogue*, *insufficient permissions/access*, *needs vendor/AWS support*, *root cause not determined*, *risk too high for automation*; plus recommended next steps for TechOPS.

### 5.6 Safety rules

- No write action without a matching approved record (enforced in executor).
- Approval expires (default 4h, configurable); on expiry the agent re-investigates before re-requesting, because state may have changed.
- Pre-checks before every action (e.g. resource still in the failing state, snapshot exists before storage changes where applicable).
- One action at a time; verify before the next.
- Kill switch: a config flag that disables execution globally (investigate-and-report only).
- Rate limits: max concurrent executions; max actions per resource per day.
- Prompt-injection hygiene: ticket text and log contents are treated as data; tools are allowlisted; action proposals are schema-validated.

### 5.7 Verification

After execution the agent re-runs the relevant checks (status checks, alarm states, target health, error rates, latency) over a configurable window. Pass → resolve ticket with summary. Fail → hand back to TechOPS with before/after evidence; no automatic second action without new approval.

### 5.8 ServiceNow build (in scope, on a developer instance)

Uses only Business Rules, Script Includes, UI Actions, Outbound REST Messages, and table/field changes, packaged as an update set (or scoped app).

- **Integration user** "CloudOps Agent" with OAuth client credentials; least-privilege role to read/update incidents, write work notes, and create/update the proposed-fix records.
- **Incident fields:** `Application` (choice or reference) and `Environment` (Build / Dev / QA / Prod) added to the incident form so callers supply what the agent needs for tag lookup.
- **Outbound trigger:** after-insert/update Business Rule on incident (matching the trigger criteria) → Outbound REST Message → API Gateway, signed with a shared secret (HMAC header).
- **Proposed-fix table:** `u_cloudops_proposed_fix` (incident ref, action JSON, action hash, risk, impact, rollback, status pending/approved/rejected/expired/withdrawn, approver, timestamps). Shown as a related list on the incident.
- **UI Actions** "Approve fix" / "Reject fix" on the incident, condition = current user is in the TechOPS Server Engineer Team group and a pending proposed fix exists. On click: update the record, then call API Gateway with the decision, action hash, and approver.
- **Inbound:** the agent uses the standard Table API to post work notes, update state/assignment, and resolve tickets.
- **Network:** ServiceNow (SaaS) calls a public regional API Gateway endpoint protected by HMAC signature + WAF IP allowlist of the ServiceNow instance's egress IPs; the agent calls ServiceNow over the internet via NAT. No MID Server needed.

## 6. Decided vs. builder's calls

**Decided with the user**
- Option 2: own Python agent + Step Functions on Bedrock.
- Amazon Nova is the model for the PoC (decided 2026-12-01, replacing the earlier Claude assumption).
- ServiceNow is the sole interface; TechOPS Server Engineer Team is the sole approver, same in all environments; no CR creation.
- Accounts: Build, Dev/QA, Prod. Services: EC2, ECS/EKS, RDS, Lambda, Bedrock, CI/CD. Linux + Windows.
- Basic infra auto-fix; app-level issues get justification + handover.
- ServiceNow side is part of this build, on a developer instance.
- Resources are found by `Application` + `Environment` tags.
- Exactly three accounts; multiple regions (Singapore, Mumbai, N. Virginia, Frankfurt, others).
- Agent hosted in Build (sandbox) for PoC, Dev/QA for production.

**My calls (proposed, correctable)**
- ServiceNow built with Business Rules / Script Includes / UI Actions / REST Messages only, so it works whether or not Flow Designer is licensed.
- Custom Approve/Reject buttons + proposed-fix table instead of standard approvals.
- No dependency on AWS Organizations; one CloudFormation role template per account.
- Agent owns the ticket while working and yields when a TechOPS engineer takes it.
- CI/CD on day one = AWS-native only (CodePipeline/CodeDeploy/ECS deployments); other CI tools later.
- EKS access via EKS access entries; private cluster endpoints reached from VPC-attached compute (phase 2).
- Phased delivery as in §8.
- Central deployment with per-account read-only and executor-only fix roles.
- Typed action catalogue + deterministic executor; LLM can only propose.
- Diagnostics on hosts only via allowlisted read-only SSM documents.
- Approval bound to an action hash; 4h expiry.
- Playbooks as Markdown in the repo.
- Bedrock and quota issues: diagnose and explain only.

**Left to the builder**
- IaC tool (CDK vs Terraform), repo layout, test framework.
- Lambda vs Fargate per step; exact Nova model ID / inference profile (configurable; default Nova 2 Lite).
- Initial playbook set and wording; work-note formatting.
- Observability of the agent itself (metrics, dashboards, cost tracking).
- Evaluation harness (replay past tickets / fault injection in Build account).

- Which AWS region hosts the agent stack and which Bedrock region/inference profile serves Nova (keep within the hosting region's geography where possible).
- How to verify each in-scope EC2 is SSM-managed (inventory report as an early PoC task).

## 7. Open questions

None blocking. To confirm during PoC: exact trigger category/assignment-group values; ServiceNow instance egress IPs for the allowlist; whether Flow Designer is available (optional simplification only).

## 8. Phasing

**Phase 1 — PoC (Build/sandbox account, ServiceNow developer instance)**
- Agent stack hosted in Build; targets Build account only, configured regions.
- Services: EC2 (Linux + Windows), ECS, RDS, Lambda; Bedrock diagnose-only.
- Full ServiceNow loop: trigger → findings work note → Approve/Reject → execute → verify → resolve / hand back.
- Initial playbooks for the common cases (instance down/impaired, high CPU/memory, disk full, service stopped, unhealthy targets, ECS crash loop, RDS storage/connections, Lambda errors/throttles/timeouts).
- Success = on injected faults in Build, the agent finds the right root cause, proposes the right action, executes only after approval, and verifies; and gives a categorised justification for out-of-scope faults.

**Phase 2 — Production rollout**
- Move hosting to Dev/QA; add read-only + fix roles to Dev/QA and Prod.
- Add EKS (network paths + access entries) and CI/CD rollback.
- Connect to the production ServiceNow instance.
- Grow the playbook library from real tickets.
