---
id: rds-high-connections-cpu
title: RDS high CPU or connection exhaustion
services: [rds]
symptoms: ["database slow", "too many connections", "application timeouts"]
actions: [rds.reboot, rds.failover]
---
## Checks
1. `rds_status`: cpu_avg_1h, connections_max_1h, multi_az, recent_events.
2. `cloudwatch_metrics` AWS/RDS CPUUtilization, DatabaseConnections, ReadLatency, WriteLatency over 3h.
3. `recent_changes` for application deployments that line up with the spike.

## Likely causes
- Slow queries or a missing index after an application change.
- Connection leak in the application.
- Instance hung after a failed maintenance or a storage issue.

## Recommended action
- Instance unresponsive (status not available, events show a hang) and Multi-AZ → `rds.failover`.
- Instance unresponsive, single-AZ → `rds.reboot` (downtime of a few minutes).

## Stop and hand over when
- CPU or connections are high because of query load from the application → `application_issue` (rebooting only drops connections; it will come back).
- Instance class change needed → `outside_catalogue`.
