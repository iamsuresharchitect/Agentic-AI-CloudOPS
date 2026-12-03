---
id: ec2-high-memory
title: EC2 memory exhaustion
services: [ec2]
symptoms: ["server slow", "out of memory", "oom", "application crashed"]
actions: [ec2.restart_service, ec2.resize, ec2.reboot]
---
## Checks
1. `run_diagnostic` top_processes (free memory and top memory consumers).
2. `run_diagnostic` recent_system_logs for OOM-killer entries (Linux) or resource exhaustion events (Windows).
3. `cloudwatch_metrics` CWAgent mem_used_percent / "Memory % Committed Bytes In Use" if the agent publishes them.
4. `recent_changes` for deployments around the time memory started climbing.

## Likely causes
- A service leaking memory over days (steady climb, then OOM).
- Load grew beyond the instance size.
- OS hung after an OOM event (instance status check may fail).

## Recommended action
- An allowlisted service holds most of the memory and grew steadily → `ec2.restart_service` (buys time; flag the leak for the app owner in next steps).
- OS unresponsive / SSM offline after OOM → `ec2.reboot`.
- Memory consistently > 90% with no single leaking process → `ec2.resize` to the next allowlisted size.

## Stop and hand over when
- The leaking process is the application and restarts have not helped before → `application_issue`.
- No memory metrics and SSM offline, so the cause cannot be confirmed → `root_cause_unknown`.
