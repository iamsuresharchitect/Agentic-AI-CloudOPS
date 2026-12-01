---
id: rds-storage-full
title: RDS storage running out
services: [rds]
symptoms: ["database errors", "application cannot write", "storage full", "database slow"]
actions: [rds.increase_storage]
---
## Checks
1. `rds_status`: status, allocated_gb, free_storage_gb, recent_events ("storage-full", "storage-optimization").
2. `cloudwatch_metrics` AWS/RDS FreeStorageSpace over 24h to see the growth rate.

## Likely causes
- Normal data growth with no storage autoscaling.
- Runaway logs or temp tables (binlogs, WAL) during a large job.

## Recommended action
- Free storage < 10% of allocated, status `available` or `storage-full` → `rds.increase_storage` (up to 1.5× current; no downtime but the instance enters storage-optimization for hours and cannot be resized again for 6h).

## Stop and hand over when
- A storage modification happened in the last 6 hours (AWS limit) → `outside_catalogue`.
- Growth is from one runaway job or WAL/binlog retention → `application_issue`.
