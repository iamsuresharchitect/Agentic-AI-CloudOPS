---
id: ec2-disk-full
title: EC2 disk full
services: [ec2]
symptoms: ["disk full", "no space left", "application failing to write", "server slow"]
actions: [ec2.cleanup_disk, ec2.extend_volume]
---
## Checks
1. `run_diagnostic` disk_usage: which filesystem is full and which directories are largest. Also check inode usage.
2. `ec2_describe`: volume ids and sizes.
3. `run_diagnostic` recent_system_logs for "No space left on device".

## Likely causes
- Rotated or old logs and temp files piling up.
- Application data growing (uploads, caches, database files).
- Volume simply too small for its normal workload.

## Recommended action
- Most space is in old logs or temp files → `ec2.cleanup_disk` with `linux_logs` (Linux) or `windows_temp` (Windows). Deletes only files older than 7 days in fixed locations.
- Space is legitimate data and usage > 90% → `ec2.extend_volume` (up to 2× current size; grows the filesystem online).

## Stop and hand over when
- Space is used by database files or application data directories → `risk_too_high` (never delete application data).
- Inodes are exhausted by millions of small application files → `application_issue`.
- Volume is instance-store (cannot be extended) → `outside_catalogue`.
