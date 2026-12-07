---
title: CloudOps Agent
subtitle: Solution document: governed agentic AI for AWS infrastructure operations
version: 1.3 (four managed regions; office deployment; Re-investigate button)
date: 7 December 2026
owner: Suresh Ramalingam
audience: TechOPS Server Engineer Team, cloud architecture, security review
status: Proof of concept complete in sandbox; not yet approved for production
---

# 1. Executive summary

The CloudOps Agent is one governed AI engineer for AWS business-as-usual operations. When a ServiceNow incident says that a server or application is down or slow, the agent finds the AWS resources behind it, investigates them, explains the root cause, and proposes a fix. A member of the TechOPS Server Engineer Team approves or rejects the fix in ServiceNow. Only after approval does a separate, non-AI executor apply exactly the approved change, check that it worked, and resolve the ticket. When the agent cannot fix something, it hands the ticket to TechOPS with a plain-English justification and the evidence it gathered.

It was built to remove the single-person dependency in infrastructure triage, to make first-line investigation faster, and to deal with common infrastructure faults without building a separate bot for every problem.

**Where it stands.** The complete loop runs in an AWS sandbox (ap-south-1) against a ServiceNow developer instance. Six live drills passed: a stopped Linux server, a stopped nginx service, a stopped IIS service on Windows, a Lambda code bug (correctly handed over, not "fixed"), Lambda throttling, and a negative safety test in which an approved fix was refused because the resource was not opted in. 298 automated tests pass. Monitoring, alerting and remote Terraform state are in place. Release 1.1 configures the agent, deployed in Mumbai (ap-south-1), to manage resources in four regions: Mumbai, Singapore (ap-southeast-1), N. Virginia (us-east-1) and Frankfurt (eu-central-1).

**What is still needed before production** is listed in section 13: an evaluation set, connection of the Dev/QA and Prod accounts, live tests of the remaining fix types, and security sign-off.

| Item | Value |
|---|---|
| Interface | ServiceNow incidents (category Infrastructure) |
| Approver | TechOPS Server Engineer Team (ServiceNow group) |
| AI model | Amazon Nova Pro on Amazon Bedrock (APAC inference profile) |
| Orchestration | AWS Step Functions, one run per incident; 9 AWS Lambda functions in Python 3.12 |
| Infrastructure as code | Terraform 1.10+ (AWS provider 6.x), state in S3 with native locking |
| Accounts | Agent account (hosting) plus target accounts (Build/sandbox, Dev/QA, Prod) |
| Services covered | EC2 Linux and Windows, ECS, RDS, Lambda, Bedrock usage, load balancer health |
| Source | github.com/iamsuresharchitect/Agentic-AI-CloudOPS, branch feat/poc-phase1 |

# 2. Problem, goals and scope

## 2.1 Problem

- Infrastructure triage depends on a few experienced people. When they are busy or away, "server down" and "application slow" tickets wait.
- First-line checks (is the instance running, is the service up, is the disk full, is the database available, is Lambda throttling) are repetitive but need AWS access and know-how.
- Simple fixes (start a server, restart a service, grow a disk) are often delayed by the triage, not by the fix itself.

## 2.2 Goals

1. Investigate every infrastructure incident within minutes, using the same evidence-based method every time.
2. Fix common infrastructure faults end to end, but only with a human approval for every change.
3. When it cannot fix something, explain why, with evidence, so TechOPS starts from a diagnosis rather than from zero.
4. One general agent driven by playbooks and a typed action catalogue, not one bot per problem.
5. Keep ServiceNow as the only interface for callers and engineers.

## 2.3 Scope

| In scope | Out of scope (this phase) |
|---|---|
| ServiceNow incidents in category Infrastructure | Change-ticket creation for Prod (TechOPS does this when required) |
| Resource discovery by tags Application and Environment | Application code fixes (handed over as application issues) |
| EC2 (Linux, Windows), ECS, RDS, Lambda, ALB target health, Bedrock usage | EKS and CI/CD rollback (designed, not built) |
| Read-only diagnostics through SSM documents | Fixes on resources without the opt-in tag |
| 16 typed fix actions, each approval-gated | Autonomous fixes without approval |

## 2.4 Requirements

| ID | Requirement | How it is met |
|---|---|---|
| R1 | Every action needs TechOPS approval | Step Functions waits on a task token; only the approval endpoint can resume it, after group and hash checks |
| R2 | Troubleshoot "down or slow" end to end | Health sweep plus Nova investigation with read-only tools and 12 playbooks |
| R3 | Justify when it cannot fix | Result schema requires category, root cause and a justification of at least five words |
| R4 | One general agent | Playbooks and action catalogue are data; no per-problem bots |
| R5 | ServiceNow is the interface | Business Rule, UI Actions, work notes, comments, proposed-fix table |
| R6 | Works across Build, Dev/QA, Prod | Agent account plus per-account target roles; Prod searched only when the ticket names Prod |
| R7 | Low cost | Serverless, pay-per-use; idle cost about $0.25 per day |
| R8 | Auditable | Transcripts in S3, workflow history, CloudTrail, work notes on the ticket |

# 3. Solution overview

The solution separates **thinking** from **doing**:

- The **AI** (Amazon Nova) only reads. It can call read-only tools and read playbooks, and it ends by submitting structured findings. It has no permission to change anything.
- **Humans** decide. The proposed fix is shown in ServiceNow with its impact and rollback, and a TechOPS engineer clicks Approve fix or Reject fix.
- A **deterministic executor** acts. It runs only the approved action, with its own narrowly scoped role, and verifies the result.

![CloudOps Agent: solution architecture](../architecture.jpg)

*Figure 1. Solution architecture.*

# 4. Architecture

## 4.1 Accounts and zones

| Zone | What runs there |
|---|---|
| ServiceNow | Incident form, Business Rule and Script Include that sign and send events, Approve fix and Reject fix UI Actions, the proposed-fix table, the agent's integration user |
| AWS agent account | WAF and API Gateway, Step Functions, 9 Lambda functions, DynamoDB, S3, Secrets Manager, SSM kill switch, CloudWatch alarms and dashboard, Bedrock access |
| AWS target accounts | Two IAM roles (read-only and fix), CloudOps SSM documents, and the resources being supported |

In the proof of concept the agent account and the target account are the same sandbox account. In production the agent runs in Dev/QA and assumes roles in each target account.

## 4.2 Regions

The agent stack is deployed once, in its **home region**, Mumbai (ap-south-1). From there it manages resources in every region listed in `regions` in `config/settings.json`.

| Region | Code | Role | What is deployed there |
|---|---|---|---|
| Mumbai | ap-south-1 | Home region and managed region | Agent stack (API, WAF, Step Functions, Lambda, DynamoDB, S3, secrets, monitoring), Terraform state bucket, IAM roles (global), CloudOps SSM documents |
| Singapore | ap-southeast-1 | Managed region | CloudOps SSM documents only |
| N. Virginia | us-east-1 | Managed region | CloudOps SSM documents only |
| Frankfurt | eu-central-1 | Managed region | CloudOps SSM documents only |

- **Discovery:** for every incident the agent searches each listed region for resources tagged with the incident's Application and Environment, so one ticket can cover resources in several regions.
- **Action:** each resource keeps its region. Investigation and the approved fix call the AWS APIs of that region.
- **IAM:** the read-only and fix roles are global, and their policies allow any region (`arn:aws:ec2:*:...`), so no per-region IAM is needed.
- **SSM documents** are regional, so the target stack runs once per region (one Terraform workspace each, `create_roles=false` outside Mumbai).
- **AI data path:** Amazon Nova is always called in Mumbai through the APAC inference profile. Evidence about resources in N. Virginia or Frankfurt is therefore processed in Asia-Pacific; include this in the security and data-residency sign-off.
- **Cost and speed:** each extra region adds a few API calls per incident (seconds, fractions of a cent). List only regions that run workloads.
- **Adding or removing a region:** edit `regions`, redeploy the agent stack, and run the target stack for that region.

## 4.3 Components

| Component | Technology | Purpose |
|---|---|---|
| Edge | AWS WAF (IP allowlist), API Gateway REST API | Only ServiceNow's outbound IP can reach /intake and /approval; 20 requests per second, burst 40 |
| intake | Lambda | Verifies HMAC and timestamp, re-reads the incident from ServiceNow, starts the workflow |
| investigate | Lambda (900 s) | Resolves resources, runs the health sweep, runs the Nova tool-use loop, saves the transcript |
| ask_caller | Lambda | Posts a clarifying question to the caller and waits up to 2 hours |
| request_approval | Lambda | Writes the proposed fix to ServiceNow and stores the task token |
| approval_callback | Lambda | Checks HMAC, approver group and action hash, then resumes the workflow |
| execute | Lambda (900 s, executor role) | Kill switch, run-once claim, opt-in tag, rate limit, precheck, act, verify (780 s budget) |
| closeout | Lambda | Resolves the ticket, or hands it to TechOPS with the reason |
| mark_expired, execution_failed | Lambda, EventBridge | Approval timeouts; failed or timed-out runs are handed over |
| Workflow | Step Functions | One run per incident with wait states for caller answers and approval |
| State | DynamoDB table cloudops-incidents | Workflow state per incident, run-once claims, per-resource rate limits |
| Transcripts | S3 (90-day expiry) | Full investigation transcripts for audit |
| Secrets | Secrets Manager | ServiceNow OAuth client and the shared HMAC key |
| Kill switch | SSM parameter /cloudops/execution_enabled | No fix runs while it is false, even if approved |
| AI | Amazon Bedrock Converse API, Nova Pro | Reasoning, tool selection, structured findings |
| Target roles | IAM CloudOpsAgentReadOnly, CloudOpsAgentFix | Read evidence; apply approved fixes on opted-in resources |
| SSM documents | CloudOps-Diag-*, CloudOps-Fix-* | Fixed, reviewed commands for diagnostics and fixes on servers |
| Monitoring | CloudWatch alarms, SNS, dashboard, log groups | Alerts on failures and throttling; 30-day logs |

# 5. Packet flow, step by step

![CloudOps Agent: packet flow](../packet-flow.jpg)

*Figure 2. Packet flow for one incident. Teal is the agent path; amber dashed is the human approval path.*

A narrated video (packet-flow-narrated.mp4, about 3.5 minutes) and an animated GIF (packet-flow.gif) walk through the same 12 steps. Both are delivered with this document.

| Step | From → to | Protocol and authentication | What happens |
|---|---|---|---|
| 1 | Caller → ServiceNow | ServiceNow UI | Incident raised with category Infrastructure, Application and Environment |
| 2 | Business Rule → API Gateway /intake | HTTPS POST, header X-CloudOps-Signature: sha256=base64(HMAC-SHA256), timestamp | The event is signed with the shared key and sent asynchronously |
| 3 | WAF → intake Lambda | WAF IP allowlist; HMAC verified within a 300-second window | Unsigned, stale or foreign requests are refused; the incident is re-read from ServiceNow over OAuth |
| 4 | intake → Step Functions | IAM (states:StartExecution) | One run per incident; the ticket is assigned to cloudops.agent with a work note |
| 5 | investigate → target account | STS AssumeRole CloudOpsAgentReadOnly | Resources found by tag; health sweep of EC2, services (SSM), ECS, RDS, Lambda |
| 6 | investigate ↔ Bedrock | Bedrock Converse API, IAM | Nova calls read-only tools and playbooks (up to 20 turns) and submits findings |
| 7 | request_approval → ServiceNow | OAuth 2.0 client credentials, Table API | Findings as work notes; a proposed-fix record with impact and rollback; workflow waits (task token, 4 hours) |
| 8 | TechOPS engineer → ServiceNow | ServiceNow UI Action | Approve fix or Reject fix, visible only to the TechOPS group |
| 9 | ServiceNow → /approval → approval_callback | HTTPS, HMAC, WAF | Approver group, proposal state and the SHA-256 action hash are checked |
| 10 | approval_callback → Step Functions | SendTaskSuccess with the approved hash | The run resumes with exactly what was approved |
| 11 | execute → target account | Kill switch read; STS AssumeRole CloudOpsAgentFix (executor only) | Opt-in tag, rate limit and live precheck; action runs once; result verified |
| 12 | closeout → ServiceNow | OAuth, Table API | Ticket resolved with what was done in the past tense, or handed to TechOPS with the reason |

**Other paths.** If the agent needs information, it asks the caller in ServiceNow and waits up to 2 hours. If nobody approves within 4 hours, the proposal expires and the ticket is handed over. If the fix is rejected, blocked, fails or does not verify, closeout hands the ticket to TechOPS and says why. Any failed or timed-out workflow is caught by EventBridge and handed over, and raises an alarm.

# 6. Technology stack

| Layer | Technology | Version or setting | Why this choice |
|---|---|---|---|
| Ticketing | ServiceNow | Table API, Business Rule, Script Include, UI Actions, custom table | Existing tool of record for TechOPS |
| Integration auth | OAuth 2.0 client credentials; HMAC-SHA256 | Scope useraccount; 300-second replay window | No passwords stored; signed inbound events |
| Edge | AWS WAF v2, Amazon API Gateway (REST) | IP allowlist; throttling 20/40 | Simple, cheap, private to ServiceNow |
| Compute | AWS Lambda | Python 3.12, 512 MB, 60–900 s | Pay per use; no servers to patch |
| Orchestration | AWS Step Functions (Standard) | waitForTaskToken | Long waits for humans at no compute cost; full history |
| AI | Amazon Bedrock, Amazon Nova Pro | apac.amazon.nova-pro-v1:0, Converse API, tool use | AWS-native, in-region, cost-effective; model is configurable |
| Data | Amazon DynamoDB, Amazon S3 | On-demand; S3 lifecycle 90 days | Serverless state and audit trail |
| Secrets and config | AWS Secrets Manager, SSM Parameter Store | cloudops/servicenow, cloudops/hmac, /cloudops/execution_enabled | Central secrets; one-switch stop |
| Server access | AWS Systems Manager Run Command | Custom CloudOps-* documents | No SSH or RDP; reviewed command sets |
| Identity | AWS IAM, STS | Cross-account roles; tag-based conditions | Least privilege; opt-in per resource |
| Observability | Amazon CloudWatch, Amazon SNS, AWS CloudTrail | 4 alarms, dashboard, 30-day logs | Alert on agent failures; audit |
| Infrastructure as code | Terraform | 1.10+; providers aws ~> 6.0, archive ~> 2.4, random ~> 3.6 | Team preference; reusable stacks |
| Terraform state | Amazon S3 | Versioned, encrypted, use_lockfile | Shared, recoverable, locked |
| Language and libraries | Python | boto3, pydantic 2, httpx, PyYAML | Typed models, validation, small footprint |
| Testing | pytest, moto | 298 tests | AWS mocked; no cloud needed to test |
| Operator shell | AWS CloudShell (bash) | Python 3.12, Terraform, AWS CLI v2 | Only shell allowed in the office sandbox |

# 7. How the agent works

## 7.1 Resource discovery

The agent reads Application and Environment from the incident and uses the Resource Groups Tagging API to find matching resources in each configured account and region (four regions in release 1.1: ap-south-1, ap-southeast-1, us-east-1, eu-central-1). Terminated or deleted resources still listed by the tag index are dropped by a live check. ARNs are parsed for EC2, RDS, ECS, Lambda and load balancers.

## 7.2 Deterministic health sweep

Before the model starts, a fixed sweep checks every resource and puts the results in the model's first message:

- EC2: instance state and status checks; services named in the Services tag, checked through SSM.
- ECS: running versus desired tasks.
- RDS: status and free storage.
- Lambda: recent errors and throttles, and reserved concurrency set to zero.

A finding from the sweep cannot be ignored: a "no issue found" result is rejected if the sweep found a problem.

## 7.3 Investigation loop (Amazon Nova)

- Bedrock Converse API with a manual tool-use loop, up to 20 turns, with turn-budget notes.
- 14 read-only tools: resolve_resources, cloudwatch_metrics, cloudwatch_alarms, logs_query, recent_changes (CloudTrail), health_events, run_diagnostic (CloudOps-Diag-* only), ecs_service_status, rds_status, lambda_status, elb_target_health, security_group_rules, bedrock_usage, read_playbook.
- 12 playbooks: instance down, service stopped, disk full, high CPU, high memory, ECS crash loop, unhealthy targets, RDS storage full, RDS connections or CPU, Lambda errors/throttles/timeouts, Bedrock throttling, generic slowness.
- On the last two turns the model is forced to call submit_result.
- Ticket text and log output are wrapped as data, never as instructions, and tool output is truncated.

## 7.4 Findings contract

The model must return one of: fix_proposed, cannot_fix, needs_info, or no_issue_found. Validation rules:

- fix_proposed needs at least one catalogue action, a root cause, and medium or high confidence.
- cannot_fix needs a category (for example application_issue) and a justification of at least five words.
- Parameters are normalised (for example ServiceName becomes service_name) and validated against each action's typed model.

## 7.5 Fix action catalogue

| Service | Action | Notes |
|---|---|---|
| EC2 | ec2.start, ec2.reboot, ec2.stop_start | Instance must be stopped or impaired as the precheck expects |
| EC2 | ec2.restart_service | Allowed services only (nginx, httpd, W3SVC by default) |
| EC2 | ec2.cleanup_disk | Fixed path sets only (Linux logs and temp; Windows temp) |
| EC2 | ec2.extend_volume | Grows the EBS volume and file system |
| EC2 | ec2.resize | Allowed instance types only |
| ECS | ecs.force_new_deployment, ecs.set_desired_count | |
| RDS | rds.reboot, rds.failover, rds.increase_storage | |
| Lambda | lambda.set_memory, lambda.set_timeout | |
| Lambda | lambda.set_reserved_concurrency, lambda.remove_reserved_concurrency | Precheck refuses values that break the account's unreserved minimum |

Each action defines its parameters, precheck, execution, verification, impact text and rollback text. The action hash (SHA-256 over incident, proposal and actions) is shown in ServiceNow and checked again at execution.

# 8. Security model

## 8.1 Layers

| Layer | Control |
|---|---|
| Network | WAF allows only ServiceNow's outbound IP; HTTPS only |
| Message | HMAC-SHA256 signature with a 300-second window; the incident is re-read from ServiceNow, never trusted from the payload |
| AI boundary | The model has read-only tools; it can only propose actions from the typed catalogue |
| Human approval | Approve fix is limited to the TechOPS group; the approval carries the action hash |
| Execution identity | Only the executor Lambda can assume CloudOpsAgentFix; the agent role cannot |
| Opt-in | Every fix-role write needs the resource tag cloudops:managed=true; the executor also re-reads tags live and refuses untagged resources |
| Run once | Conditional DynamoDB claim stops double execution |
| Kill switch | /cloudops/execution_enabled must be true |
| Rate limit | At most 3 actions per resource per day |
| Prechecks and verify | Live state checked before acting; result verified after |
| Environment rule | Prod resources are searched only when the ticket names Prod; no fix is ever auto-approved in any account |
| Audit | Step Functions history, S3 transcripts, CloudTrail, work notes |

## 8.2 IAM roles

| Role | Assumed by | Permissions |
|---|---|---|
| Agent role (agent account) | 8 agent Lambdas | Bedrock invoke, DynamoDB items with keys starting inc#, S3 transcripts, secrets read, assume CloudOpsAgentReadOnly |
| Executor role (agent account) | execute Lambda | As above, plus assume CloudOpsAgentFix |
| CloudOpsAgentReadOnly (target) | Agent and executor roles | Describe and list APIs, metrics, logs, CloudTrail lookup, SSM SendCommand for CloudOps-Diag-* documents only |
| CloudOpsAgentFix (target) | Executor role only | Catalogue writes only, each conditioned on aws:ResourceTag/cloudops:managed = true; no terminate or delete |

## 8.3 Data handling

Incident text, resource metadata, metrics and log excerpts are sent to Amazon Bedrock in the configured region (APAC inference profile), including evidence about resources in the US and EU regions. Bedrock does not use the data to train models. Secrets are never sent to the model. Security sign-off on this data flow is still required (section 13).

# 9. ServiceNow integration

| Item | Configuration |
|---|---|
| Approver group | TechOPS Server Engineer Team |
| Agent user | cloudops.agent (integration user, roles itil and u_cloudops_proposed_fix_user) |
| OAuth | Client-credentials grant, client "CloudOps Agent", auth scope useraccount |
| Incident fields | Application and Environment (choice or string), category Infrastructure triggers the agent |
| Table | u_cloudops_proposed_fix: incident, proposal ID, action summary, impact, rollback, action hash, state |
| Business Rule | CloudOps incident outbound: after insert or update, calls the Script Include asynchronously |
| Script Include | Builds the payload, signs it with HMAC, posts to /intake or /approval |
| UI Actions | Approve fix, Reject fix (condition: user is in the TechOPS group and the proposal is pending); Re-investigate (TechOPS only, no pending fix): starts a fresh read-only investigation after a hand-over or when the situation changes |
| Comments | Only the Caller's comment answering the agent's question resumes an investigation. Comments never start or restart the agent, and are never treated as instructions |
| System properties | x_cloudops.intake_url, x_cloudops.approval_url, x_cloudops.hmac_secret |
| Resolution | Close code "Solution provided" (configurable as snow_resolution_code) |

# 10. Observability and operations

| Item | Detail |
|---|---|
| Alarms (to SNS topic cloudops-alerts, email) | cloudops-workflow-failures, cloudops-lambda-errors, cloudops-lambda-throttles, cloudops-bedrock-throttles |
| Dashboard | cloudops-agent: workflow runs, Lambda errors, Nova calls/throttles/latency, WAF allowed and blocked, investigation duration |
| Logs | /cloudops/lambda/<function>, 30 days |
| Per-ticket evidence | Work notes on the incident; full transcript in S3; scripts/show_incident.py prints the stored state |
| Kill switch | aws ssm put-parameter --name /cloudops/execution_enabled --value false --overwrite |

Day-to-day commands are in Appendix A, section 13.

# 11. Testing and validation

## 11.1 Automated tests

298 pytest tests run without AWS (moto mocks): configuration, models and validators, security (HMAC), state store, tools, actions, handlers, playbooks, ServiceNow client and rendering, Terraform policy and structure checks, and end-to-end workflow tests.

## 11.2 Live drills (sandbox, ap-south-1)

| Drill | Fault injected | Agent outcome | Result |
|---|---|---|---|
| 1 | Linux EC2 instance stopped | Proposed ec2.start; approved; started and verified; resolved | Passed |
| 2 | nginx stopped on Linux | Proposed ec2.restart_service nginx; approved; verified; resolved | Passed |
| 3 | IIS (W3SVC) stopped on Windows | Proposed ec2.restart_service W3SVC; approved; verified; resolved | Passed |
| 4 | Lambda code bug raising errors | cannot_fix, category application_issue, with evidence; handed over | Passed |
| 5 | Lambda reserved concurrency 0 (throttling) | Proposed lambda.remove_reserved_concurrency; approved; verified; resolved | Passed |
| 6 | Negative: opt-in tag removed, nginx stopped | Fix proposed and approved, then blocked: "not tagged cloudops:managed=true … Nothing was changed." | Passed |

The IAM policy simulator also confirmed that the fix role is allowed on tagged resources, denied on untagged ones, and denied for terminate.

# 12. Troubleshooting

## 12.1 Operating the agent

| Symptom | Likely cause | Fix |
|---|---|---|
| ServiceNow events never arrive; WAF shows blocked requests | Instance outbound IP not in servicenow_egress_cidrs | Find the IP (Appendix A step 6), add it to terraform/agent/terraform.tfvars, tf apply |
| Intake returns 401 invalid signature | x_cloudops.hmac_secret differs from the AWS secret cloudops/hmac | Copy the secret again (Appendix A step 9.9) |
| Token works but every ServiceNow call returns 403 | OAuth client has no auth scope | Assign scope useraccount to the OAuth client |
| 403 creating proposed fixes | cloudops.agent lacks u_cloudops_proposed_fix_user | Grant the role |
| Fix worked but ticket not resolved | Instance requires another close code | Set snow_resolution_code in config/settings.json; redeploy the agent stack |
| Ticket handed over: "not tagged cloudops:managed=true" | Resource is not opted in | Tag the instance and its volumes, then raise the incident again |
| Approved fix did nothing; note says execution is disabled | Kill switch is false | Set /cloudops/execution_enabled to true when fixes are allowed |
| Lambda fix refused: "below its minimum" | Account keeps at least 10 unreserved concurrency | Agent proposes remove_reserved_concurrency instead; raise the account quota if needed |
| "Server is not SSM-managed" | No instance profile with AmazonSSMManagedInstanceCore, or no route to SSM | Attach the policy; give the subnet internet or VPC endpoints |
| Alarm email: workflow failures | A run failed or timed out | aws stepfunctions list-executions --status-filter FAILED; read /cloudops/lambda/* logs; the ticket was already handed over |
| Alarm email: Bedrock throttles | Model quota reached | Check Bedrock service quotas; investigations hand over meanwhile |
| terraform: command not found in CloudShell | Session helper not loaded | source scripts/cloudshell_env.sh |
| No space left on device in CloudShell | Plain terraform put providers in $HOME | Delete terraform/*/.terraform; use tf and tfinit |
| Error acquiring the state lock | Another apply is running, or one was interrupted | Wait; if certain nothing is running, tf force-unlock <LOCK_ID> |

## 12.2 Issues met while building, and how they were fixed

| Issue | Root cause | Fix in the solution |
|---|---|---|
| Nova looped or wandered and never submitted | No turn budget | Turn-budget notes; forced submit_result on the last 2 turns; maximum 20 turns |
| Drill tickets returned no_issue_found | The word "drill" made the model assume a test | Deterministic health sweep before the model; no_issue_found rejected when the sweep finds a problem |
| SSM diagnostics returned empty output | Multi-step documents return output per step | Fetch output per plugin (linux or windows step) |
| Nova Lite under-investigated | Smaller model | Switched to Nova Pro and added the health sweep |
| Actions rejected for ServiceName vs service_name | Model used CamelCase | Parameter hints in the prompt and automatic normalisation |
| Ticket not resolved after a successful fix | Instance data policy requires a valid close code | Configurable snow_resolution_code ("Solution provided") |
| 403 on every ServiceNow call | OAuth client without scope | Scope useraccount on the client |
| 403 on proposed-fix table | Missing table role | Role u_cloudops_proposed_fix_user on cloudops.agent |
| AWS refused setting reserved concurrency | Account limit of 10 with minimum 10 unreserved | New action remove_reserved_concurrency; precheck on account limits; exec_failed hand-over |
| Throttling not seen after metrics aged out | Metric window | Sweep checks the configuration (reserved concurrency 0), not only metrics |
| RDS and Lambda ARNs mis-parsed | Colons inside resource names | ARN split limited to six parts |
| Terminated instances investigated | Tag index lists deleted resources for a while | Live existence check in resolve |
| Lambda crashed when ServiceNow secret was empty | Client built at import | Lazy client creation |
| CDK dependency cycle | Cross-stack references | Moved to Terraform with separate stacks |
| Literal \n in close-out notes | Escaped newline in template | Real newlines in notes |
| Windows file encoding errors (cp1252) | Default encoding | Read and write files as UTF-8 |
| Git Bash rewrote /cloudops/... paths | MSYS path conversion | MSYS_NO_PATHCONV=1 for AWS CLI calls |
| "Not eligible for Free Tier" on launch | Free Tier account plan | Eligible instance types (t3.micro, t3.small, c7i-flex.large) |
| CloudShell home folder full | Terraform providers are large | Session helper keeps providers in /tmp (TF_DATA_DIR) |

## 12.3 Useful diagnostic commands

```bash
# What the agent stored for a ticket
python scripts/show_incident.py INC0010001 <REGION>

# Recent workflow runs and their status
aws stepfunctions list-executions --state-machine-arn arn:aws:states:<REGION>:<ACCOUNT_ID>:stateMachine:cloudops-incident --max-results 10

# Which states a run went through
aws stepfunctions get-execution-history --execution-arn <EXECUTION_ARN> \
  --query "events[?type=='TaskStateEntered'].stateEnteredEventDetails.name"

# Logs for one function
aws logs tail /cloudops/lambda/investigate --since 1h

# Alarms currently firing
aws cloudwatch describe-alarms --alarm-name-prefix cloudops- --state-value ALARM

# Is execution enabled?
aws ssm get-parameter --name /cloudops/execution_enabled --query Parameter.Value

# Is a resource opted in?
aws ec2 describe-tags --filters Name=resource-id,Values=<INSTANCE_ID> Name=key,Values=cloudops:managed

# Can the ServiceNow agent user log in? (reads the AWS secret; never prints it)
python scripts/snow_check_agent.py https://<instance>.service-now.com <REGION>
```

# 13. Limitations and road to production

| Area | Status | Needed |
|---|---|---|
| Accuracy measurement | Each drill ran once | Evaluation set: repeated scenarios with a scorecard |
| Accounts | Single sandbox account | Connect Dev/QA (hosting) and Prod target roles |
| Regions | Four regions configured; live drills ran in Mumbai only | Run at least one drill in Singapore, N. Virginia and Frankfurt; confirm SCPs allow all four |
| Fix coverage | 5 actions proven live | Live tests of cleanup_disk, resize, extend_volume, RDS and ECS actions |
| Services | No EKS, no CI/CD rollback | Add tools, playbooks and actions |
| IAM | Opt-in tag on all writes | Narrow ModifyInstanceAttribute and UpdateFunctionConfiguration further |
| Governance | Not reviewed | Security review; sign-off on sending ticket and log text to Bedrock; change-management alignment for Prod |
| CloudShell guide | Verified end to end in the office sandbox (7 December 2026, step 10 passed) | Run the fault drills (step 12) in the office account |

# 14. Cost (sandbox, ap-south-1)

| Item | Approximate cost |
|---|---|
| Agent stack idle (API, Step Functions, Lambda, DynamoDB, S3, secrets, alarms) | About $0.25 per day |
| Per incident (Lambda, Step Functions, Nova Pro tokens) | A few cents |
| Drill resources (two EC2 servers, RDS, ECS, Lambda) | About $3 to $4 per day; destroy when not drilling |

# 15. Decisions

| Decision | Chosen | Alternatives considered | Reason |
|---|---|---|---|
| Agent framework | Own Python agent plus Step Functions | Agent frameworks, Bedrock Agents | Full control of approvals and audit; no extra runtime |
| Model | Amazon Nova Pro | Claude on Bedrock, Nova Lite | Requested for the PoC; Pro needed for investigation quality |
| Execution | Native inline (Lambda + SSM) | Separate automation service | Lower cost and fewer moving parts |
| IaC | Terraform | CloudFormation, CDK | Team preference; avoided CDK cycles |
| Home region | ap-south-1 (Mumbai) | ap-southeast-1 | Team location |
| Managed regions | ap-south-1, ap-southeast-1, us-east-1, eu-central-1 | One agent per region | One agent manages all regions; IAM is global and SSM documents are deployed per region |
| Install folder | ~/cloudops-agentic-ai-poc | ~/cloudops | Keeps this solution separate from the existing cloudops-poc deployment in the same CloudShell |
| CloudShell values | REGION and OTHER_REGIONS in ~/.cloudops-agentic-ai-poc.env; tf re-initialises after restarts | Placeholders replaced by hand | The first office deployment showed that hand-replaced placeholders and lost Terraform data after CloudShell restarts were the main sources of errors |
| Approval | ServiceNow UI Actions + task token | Slack, email | ServiceNow is the only interface |
| Safety | Opt-in tag per resource | Account-wide permissions | Limits blast radius during rollout |

# Appendix A. Build and setup commands (AWS CloudShell)

This appendix is the complete setup guide (docs/SETUP.md in the release), with every command needed to build the solution from the release zip in a fresh account using AWS CloudShell.

<!-- include: ../../SETUP.md -->

# Appendix B. Developer commands used to build the solution (Windows)

These are the commands used on the developer workstation (Windows 11, Git Bash and PowerShell) during the build.

## B.1 Environment and tests

```bash
git clone https://github.com/iamsuresharchitect/Agentic-AI-CloudOPS.git
cd Agentic-AI-CloudOPS
git checkout feat/poc-phase1
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
.venv/Scripts/python -m pytest -q                       # 298 tests, no AWS needed
.venv/Scripts/python -m pytest tests/infra -q            # Terraform structure and policy tests
```

## B.2 AWS profile and model access

```bash
aws configure --profile cloudops-agentic-ai-admin       # region ap-south-1
export AWS_PROFILE=cloudops-agentic-ai-admin MSYS_NO_PATHCONV=1
aws sts get-caller-identity
aws bedrock list-inference-profiles --region ap-south-1 --query "inferenceProfileSummaries[?contains(inferenceProfileId,'nova')].inferenceProfileId"
```

## B.3 Build and deploy

```bash
bash scripts/build_lambda.sh                             # or: powershell -File scripts/build_lambda.ps1
bash scripts/preflight_names.sh ap-south-1 ap-southeast-1 us-east-1 eu-central-1   # before a first deploy: no name clashes
cd terraform/bootstrap && terraform init && terraform apply
cd ../agent    && terraform init -backend-config=backend.hcl && terraform plan -out tfplan && terraform apply tfplan
cd ../target   && terraform init -backend-config=backend.hcl && terraform workspace select -or-create ap-south-1 && terraform apply
for r in ap-southeast-1 us-east-1 eu-central-1; do    # SSM documents in the other managed regions
  terraform workspace select -or-create $r && terraform apply -var region=$r -var create_roles=false
done
terraform workspace select ap-south-1
cd ../drill    && terraform init -backend-config=backend.hcl && terraform apply
terraform fmt -check -recursive terraform && terraform validate
```

## B.4 Moving Terraform state to S3 (done once)

```bash
mkdir -p .superpowers/state-backup && cp terraform/agent/terraform.tfstate .superpowers/state-backup/agent.tfstate
cd terraform/agent && terraform init -migrate-state -force-copy -backend-config=backend.hcl
terraform plan                                           # must show: No changes
aws s3 ls s3://cloudops-tfstate-<ACCOUNT_ID>-<REGION> --recursive
```

## B.5 Secrets and ServiceNow checks

```bash
bash scripts/store_snow_secret.sh                        # hidden prompts; nothing echoed
python scripts/snow_check_agent.py https://<instance>.service-now.com ap-south-1   # OAuth token and access
python scripts/snow_smoke.py                             # end-to-end ServiceNow smoke test
```

## B.6 Drill operations

```bash
aws ssm put-parameter --name /cloudops/execution_enabled --value true --overwrite --region ap-south-1
aws ssm send-command --instance-ids <INSTANCE_ID> --document-name AWS-RunShellScript \
  --parameters 'commands=["systemctl stop nginx"]' --region ap-south-1
aws lambda put-function-concurrency --function-name cloudops-drill-orders --reserved-concurrent-executions 0
aws ec2 delete-tags --resources <INSTANCE_ID> --tags Key=cloudops:managed      # negative test
aws ec2 create-tags --resources <INSTANCE_ID> --tags Key=cloudops:managed,Value=true
aws ssm put-parameter --name /cloudops/execution_enabled --value false --overwrite --region ap-south-1
```

## B.7 Monitoring checks

```bash
aws sns list-subscriptions-by-topic --topic-arn <ALERTS_TOPIC_ARN>
aws cloudwatch set-alarm-state --alarm-name cloudops-workflow-failures --state-value ALARM --state-reason "test"
aws logs describe-log-groups --log-group-name-prefix /cloudops/lambda/
```

## B.8 Release package

```bash
bash scripts/build_lambda.sh
git archive --format=zip --prefix=cloudops-agentic-ai-poc/ -o dist/cloudops-agent-<commit>.zip HEAD   # code only, no state or secrets
# then add build/lambda/ under cloudops-agentic-ai-poc/ in the same zip
# the single top-level folder means it always unpacks to ~/cloudops-agentic-ai-poc
```

## B.9 Producing this document and its media

```bash
python -m pip install pillow
python docs/solution/build/diagrams.py                   # architecture.jpg, packet-flow.jpg, video frames
python docs/solution/build/video.py                      # narrated MP4 (Windows voice) and GIF (needs ffmpeg)
node docs/solution/build/make_docx.js                    # this Word document
```

# Appendix C. Repository layout

| Path | Contents |
|---|---|
| src/cloudops/handlers/ | The 9 Lambda handlers (intake, investigate, ask_caller, request_approval, approval_callback, execute, closeout, mark_expired, execution_failed) |
| src/cloudops/agent/ | Nova tool-use loop (brain.py) and the system prompt (prompts.py) |
| src/cloudops/tools/ | Read-only tools and the tool registry |
| src/cloudops/actions/ | Typed fix catalogue (EC2, ECS, RDS, Lambda) |
| src/cloudops/playbooks/library/ | 12 troubleshooting playbooks (Markdown) |
| src/cloudops/sweep.py | Deterministic health sweep |
| src/cloudops/snow/ | ServiceNow client and note rendering |
| src/cloudops/store.py, security.py, config.py, models.py | State, HMAC, settings, result models |
| terraform/bootstrap/ | State bucket |
| terraform/agent/ | Agent account stack (API, WAF, Lambdas, workflow, data, monitoring) |
| terraform/target/ | Target-account roles and SSM documents (one workspace per region) |
| terraform/drill/ | Fault-drill resources |
| servicenow/ | Business Rule, Script Include and UI Action scripts; INSTALL.md |
| scripts/ | CloudShell helper, Lambda build, secret storage, ServiceNow checks, show_incident |
| tests/ | 298 tests |
| docs/ | Setup guide, design, plan, architecture page, this solution pack |

# Appendix D. Glossary

| Term | Meaning |
|---|---|
| Action hash | SHA-256 over the incident, proposal and actions; binds an approval to one exact change |
| Health sweep | Fixed checks run before the AI starts |
| Kill switch | SSM parameter that blocks all fixes when false |
| Opt-in tag | cloudops:managed=true on a resource, required for any fix |
| Playbook | Markdown know-how for one class of fault, readable by the model |
| Task token | Step Functions token that pauses a run until a callback resumes it |
| Target account | AWS account holding the resources being supported |
