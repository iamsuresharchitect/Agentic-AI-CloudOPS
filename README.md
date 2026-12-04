# CloudOps Agentic AI

A governed AI agent that works ServiceNow infrastructure incidents like an AWS infrastructure engineer. It
troubleshoots end to end and proposes a fix. It **changes nothing until the TechOPS Server Engineer Team approves**.
Then it executes, verifies, and resolves the ticket, or hands it back with an evidence-backed justification.

- Design: [`docs/superpowers/specs/2026-12-01-cloudops-agent-design.md`](docs/superpowers/specs/2026-12-01-cloudops-agent-design.md)
- Build plan (Phase 1 PoC): [`docs/superpowers/plans/2026-12-01-cloudops-agent-poc.md`](docs/superpowers/plans/2026-12-01-cloudops-agent-poc.md)

## How it works

```
ServiceNow incident (Category = Infrastructure)
   │  Business Rule → signed POST /intake (API Gateway + WAF allowlist)
   ▼
Step Functions (one execution per incident)
   1. Investigate   Amazon Nova on Bedrock + read-only tools + playbooks → findings work note
   2a. needs_info   ask the caller one question, wait for the reply, investigate again
   2b. cannot_fix   justification (category + next steps) → assign to TechOPS
   2c. fix_proposed proposed-fix record + "Approve fix / Reject fix" buttons (TechOPS only), wait ≤ 4h
   3. Execute       deterministic executor (no AI): re-validate → rate limit → precheck → act → verify
   4. Close out     resolve, or hand back to TechOPS with the evidence
```

Safety is built into the structure, not just the prompt:
- The AI only has read-only tools (`src/cloudops/tools/`). It can only *propose* actions from a typed catalogue
  (`src/cloudops/actions/`).
- Only the executor Lambda can assume the `CloudOpsAgentFix` role in target accounts. It only runs a proposal whose
  SHA-256 hash matches the one TechOPS approved.
- Kill switch: SSM parameter `/cloudops/execution_enabled` (deployed as `false`).
- Ticket and log text is wrapped as data. Tool output is truncated. Per-resource daily rate limit. Prod is never
  searched unless the ticket says Prod.

## Repository

| Path | What |
|---|---|
| `src/cloudops/agent/` | Nova loop on the Bedrock Converse API, system prompt |
| `src/cloudops/tools/` | Read-only tools: resolve by tags, EC2/ELB, CloudWatch/logs/CloudTrail, ECS/RDS/Lambda/Bedrock, SSM diagnostics |
| `src/cloudops/playbooks/library/` | Troubleshooting playbooks (Markdown) |
| `src/cloudops/actions/` | Action catalogue: precheck / execute / verify per action |
| `src/cloudops/handlers/` | Lambda entry points (intake, investigate, ask_caller, request_approval, approval_callback, mark_expired, execute, closeout) |
| `src/cloudops/snow/` | ServiceNow client and work-note rendering |
| `terraform/agent/` | Agent account: API + WAF, Lambdas, Step Functions (`state_machine.asl.json.tftpl`), DynamoDB, S3, secrets, kill switch |
| `terraform/target/` | Each target account: `CloudOpsAgentReadOnly` / `CloudOpsAgentFix` roles, SSM documents (per region) |
| `terraform/drill/` | Build-account fault-drill resources |
| `servicenow/` | Script Include, Business Rule, UI Actions, `INSTALL.md` |
| `docs/fault-drills.md` | Build-account drills to validate the agent |

## Run the tests (no AWS needed)

```bash
python -m venv .venv && . .venv/Scripts/activate     # Windows Git Bash; use .venv/bin/activate on Linux/macOS
pip install -e ".[dev]"
pytest -q
```

The tests use moto, botocore stubs, an in-memory ServiceNow, and a local runner that walks the same transitions as
the state machine (`tests/e2e/local_runner.py`). Infrastructure tests render the Terraform templates with
`terraform console` (skipped if Terraform is not installed).

## Set it up

Follow **[`docs/SETUP.md`](docs/SETUP.md)**: every command, in order, for **AWS CloudShell**. It covers
Terraform (agent stack, target roles, drills), the ServiceNow configuration, the first end-to-end test, the fault
drills, operations, troubleshooting and teardown.

## Extend it

- **New know-how:** add a playbook in `src/cloudops/playbooks/library/` (front matter + the four sections). The
  tests enforce the format and that every referenced action exists.
- **New fix:** add an `ActionSpec` (params model, precheck, execute, verify, impact, rollback) in
  `src/cloudops/actions/`. Add its IAM permission to `terraform/target/policies/fix-catalogue.json.tftpl`, and an SSM
  document in `terraform/target/documents/` if it runs on a host.
- **Different model:** change `model_id` in config. Only `src/cloudops/agent/brain.py` knows which Bedrock model
  runs.

Phase 2 (not in this build): host in Dev/QA, add Dev/QA + Prod targets, EKS, CI/CD rollback, production ServiceNow.
