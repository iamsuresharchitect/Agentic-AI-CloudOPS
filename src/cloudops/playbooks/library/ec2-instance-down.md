---
id: ec2-instance-down
title: EC2 instance down or unreachable
services: [ec2]
symptoms: ["server down", "server not responding", "cannot connect", "website down", "status check failed"]
actions: [ec2.start, ec2.reboot, ec2.stop_start]
---
## Checks
1. `ec2_describe`: state, state_reason, system_status, instance_status, scheduled_events, ssm_ping_status.
2. If stopped: `recent_changes` for the instance — who stopped it and when (CloudTrail StopInstances).
3. If running but status checks impaired: `ec2_console_output` for kernel panic, fsck or boot loops.
4. `health_events` for EC2 issues in the region.
5. If running and checks ok: `security_group_rules` and, behind a load balancer, `elb_target_health`.

## Likely causes
- Stopped by a person or schedule (state_reason "User initiated").
- System status check failed: underlying host problem (fix: stop/start moves the instance to new hardware).
- Instance status check failed: OS-level problem (hung OS, out of memory, full root disk, bad boot).
- Running and healthy but blocked by a security group or failing target health.

## Recommended action
- Stopped and no evidence it was stopped on purpose for maintenance → `ec2.start`.
- System status check failed → `ec2.stop_start` (note: ephemeral instance-store data is lost; public IP changes if no Elastic IP).
- Instance status check failed, console shows a hung OS or OOM → `ec2.reboot`.

## Stop and hand over when
- Stopped deliberately (change ticket, maintenance tag, CloudTrail shows a named engineer within the last hour) → `risk_too_high`.
- Console shows filesystem corruption, a failed kernel update or a boot-config error → `outside_catalogue`.
- Security group or network ACL change caused it → `outside_catalogue` (network changes are not automated).
- Open AWS Health event for the host or AZ → `needs_vendor_support`.
