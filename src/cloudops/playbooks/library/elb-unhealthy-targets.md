---
id: elb-unhealthy-targets
title: Load balancer targets unhealthy
services: [elb, ec2, ecs]
symptoms: ["502", "503", "504", "website down", "bad gateway", "service unavailable"]
actions: [ec2.restart_service, ec2.reboot, ecs.force_new_deployment]
---
## Checks
1. `elb_target_health` for the target group: which targets are unhealthy and the reason code (Target.Timeout, Target.FailedHealthChecks, Target.ResponseCodeMismatch).
2. For EC2 targets: `ec2_describe` and `run_diagnostic` service_status for the web service.
3. For ECS targets: `ecs_service_status` (running vs desired, stopped task reasons).
4. `security_group_rules` for the target's security group: is the health-check port open from the load balancer?
5. `recent_changes` for deployments or health-check setting changes.

## Likely causes
- Web service down on the target.
- Health check path returns an error after a deployment.
- Security group change blocks the health check.

## Recommended action
- EC2 target with a stopped allowlisted web service → `ec2.restart_service`.
- EC2 target hung (SSM offline, instance status check failing) → `ec2.reboot`.
- ECS tasks stuck unhealthy with no code change → `ecs.force_new_deployment`.

## Stop and hand over when
- Health check returns 5xx from application code after a deployment → `application_issue`.
- Security group or listener/health-check configuration changed → `outside_catalogue`.
