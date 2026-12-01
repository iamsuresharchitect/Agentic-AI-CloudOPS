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
| `infra/` | CDK agent stack + Step Functions definition; `infra/target/` CloudFormation for target accounts |
| `servicenow/` | Script Include, Business Rule, UI Actions, `INSTALL.md` |
| `docs/fault-drills.md` | Build-account drills to validate the agent |

## Run the tests (no AWS needed)

```bash
python -m venv .venv && . .venv/Scripts/activate     # Windows Git Bash; use .venv/bin/activate on Linux/macOS
pip install -e ".[dev]"
pytest -q
```

The tests use moto, botocore stubs, an in-memory ServiceNow, and a local runner that walks the same transitions as
the state machine (`tests/e2e/local_runner.py`). CDK tests need Node.js.

## Deploy the PoC (Build / sandbox account)

1. **Config:** copy `config/settings.example.json` to `config/settings.json` and fill in account ids, regions, the
   ServiceNow URL, allowlists and the model. The default is `us.amazon.nova-2-lite-v1:0` in `us-east-1`.
2. **Bedrock:** enable model access for the chosen Nova model in the Bedrock console.
3. **Agent stack** (in the Build account for the PoC):
   ```bash
   bash infra/scripts/build_lambda.sh
   npx cdk deploy --app "python infra/app.py" -c servicenow_egress_cidrs=<snow-egress-cidr> -c settings=config/settings.json
   ```
   Put the ServiceNow OAuth client into secret `cloudops/servicenow` as `{"client_id": "...", "client_secret": "..."}`.
4. **Target account(s):**
   `bash infra/scripts/deploy_targets.sh <profile> <agent-account-id> "nginx,httpd,W3SVC" us-east-1 ap-southeast-1 ...`
5. **ServiceNow:** follow [`servicenow/INSTALL.md`](servicenow/INSTALL.md), then run `scripts/snow_smoke.py`.
6. **Model check:** `CLOUDOPS_CONFIG=config/settings.json python -m cloudops.agent.brain --smoke`
7. **Drills:** follow [`docs/fault-drills.md`](docs/fault-drills.md) with execution disabled, then enable it:
   `aws ssm put-parameter --name /cloudops/execution_enabled --value true --overwrite`.

## Extend it

- **New know-how:** add a playbook in `src/cloudops/playbooks/library/` (front matter + the four sections). The
  tests enforce the format and that every referenced action exists.
- **New fix:** add an `ActionSpec` (params model, precheck, execute, verify, impact, rollback) in
  `src/cloudops/actions/`. Add its IAM permission to `infra/target/roles.yaml`, and an SSM document if it runs on a
  host.
- **Different model:** change `model_id` in config. Only `src/cloudops/agent/brain.py` knows which Bedrock model
  runs.

Phase 2 (not in this build): host in Dev/QA, add Dev/QA + Prod targets, EKS, CI/CD rollback, production ServiceNow.
