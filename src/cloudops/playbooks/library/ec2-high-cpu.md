---
id: ec2-high-cpu
title: EC2 high CPU / server slow
services: [ec2]
symptoms: ["server slow", "high cpu", "application slow", "timeouts"]
actions: [ec2.restart_service, ec2.resize]
---
## Checks
1. `cloudwatch_metrics` AWS/EC2 CPUUtilization (Maximum and Average, 3h and 24h).
2. For burstable types (t2/t3/t4g): `cloudwatch_metrics` CPUCreditBalance — zero means throttled.
3. `run_diagnostic` top_processes to see which process uses the CPU.
4. `recent_changes` for deployments or config changes that line up with the start of the spike.

## Likely causes
- A runaway or stuck process (one process pinned at ~100%).
- Burstable instance out of CPU credits.
- Sustained legitimate load above the instance size.
- A recent deployment introduced an inefficient code path.

## Recommended action
- One allowlisted service process is stuck at high CPU → `ec2.restart_service` for that service.
- Sustained CPU ≥ 80% average over 24h, or burstable credits exhausted, with no single runaway process → `ec2.resize` to the next allowlisted size (causes a stop/start: a few minutes of downtime).

## Stop and hand over when
- The process is not an allowlisted service, or it is a database or batch job → `outside_catalogue`.
- Spike started with a deployment and the process is the application itself → `application_issue`.
- Already at the largest allowlisted size → `outside_catalogue`.
