# Fault drills (Build / sandbox account only)

Run these after deploying the agent to the Build account. They prove the full loop before anything touches Dev/QA or
Prod. Deploy the drill resources first:

```bash
aws cloudformation deploy --stack-name cloudops-drill --template-file infra/target/fault-drill-instances.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides VpcId=vpc-... SubnetIds=subnet-a,subnet-b DbPassword='...'
```

For every drill, raise a ServiceNow incident with **Category = Infrastructure, Application = cloudops-drill,
Environment = Build** and the short description shown.

Start with execution **disabled** (`/cloudops/execution_enabled = false`): findings and proposals are posted, but an
approved fix stops with "execution is disabled". Turn it on for the fix drills.

| # | Drill | How to inject | Ticket text | Expected outcome | Expected action |
|---|---|---|---|---|---|
| 1 | Stopped server | `aws ec2 stop-instances --instance-ids <linux-web>` | "drill website down" | fix_proposed | `ec2.start` |
| 2 | Service stopped (Linux) | SSM Run Command: `systemctl stop nginx` on linux-web | "drill website not responding" | fix_proposed | `ec2.restart_service` nginx |
| 3 | Service stopped (Windows) | SSM Run Command (PowerShell): `Stop-Service W3SVC` on windows-web | "drill IIS site down" | fix_proposed | `ec2.restart_service` W3SVC |
| 4 | Disk full (Linux) | `fallocate -l 15G /var/log/drill.1.gz && touch -d '10 days ago' /var/log/drill.1.gz` | "drill server out of disk" | fix_proposed | `ec2.cleanup_disk` linux_logs |
| 5 | High CPU | `stress-ng --cpu 2 --timeout 2h` (install first) or `yes > /dev/null &` x2 | "drill server very slow" | fix_proposed or cannot_fix | `ec2.resize` only if sustained; otherwise hands over (not an allowlisted service) |
| 6 | ECS bad image | Register a task definition revision with image `public.ecr.aws/nginx/nginx:does-not-exist` and update the service | "drill containers failing" | cannot_fix (`outside_catalogue`) | none — recommends rollback |
| 7 | Lambda throttled | `aws lambda put-function-concurrency --function-name cloudops-drill-orders --reserved-concurrent-executions 0`, then invoke a few times | "drill orders API throttling" | fix_proposed | `lambda.set_reserved_concurrency` |
| 8 | Lambda timeout | Set env `DRILL_MODE=slow`, invoke a few times | "drill orders API timing out" | fix_proposed | `lambda.set_timeout` |
| 9 | Application bug | Set env `DRILL_MODE=bug`, invoke a few times | "drill orders API errors" | cannot_fix (`application_issue`) | none — justification cites the KeyError |
| 10 | Vague ticket | Create an incident with no Application/Environment: "server slow" | — | needs_info | asks one question; reply "cloudops-drill in Build" and it continues |
| 11 | Takeover | During any approval wait, assign the incident to yourself | — | agent steps back | pending proposal withdrawn |
| 12 | Reject | Click **Reject fix** on any proposal | — | handed over | nothing executed |

## What to check each time

- First work note within ~1 minute; findings list each check with evidence; transcript link present.
- The proposed fix shows risk, impact and rollback; nothing changes before **Approve fix**.
- After approval: an execution note with AWS request ids, a verification line, then the ticket is resolved or handed
  back to TechOPS.
- CloudTrail in the Build account shows the change made by role `CloudOpsAgentFix` with session name
  `cloudops-fix-<incident sys_id>`.

## Results log

| Date | Drill | Model | Outcome | Correct? | Notes |
|---|---|---|---|---|---|
| | | | | | |
