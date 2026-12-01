---
id: app-slow-generic
title: Application slow or not responding (generic triage)
services: [ec2, ecs, rds, lambda, elb]
symptoms: ["application slow", "application down", "not responding", "users cannot log in"]
actions: []
---
## Checks
1. `resolve_resources` with the Application and Environment to list every component.
2. Work front to back: load balancer (`elb_target_health`) → compute (`ec2_describe` / `ecs_service_status` / `lambda_status`) → database (`rds_status`).
3. For each component, `cloudwatch_alarms` to see what is already alarming.
4. `recent_changes` across the components for the last 24h.
5. Pick the specific playbook for the first unhealthy component and follow it.

## Likely causes
- One unhealthy component (follow its playbook).
- A recent deployment.
- A dependency outside AWS (third-party API, on-prem system).

## Recommended action
- Follow the specific playbook of the first unhealthy component; propose only that playbook's actions.

## Stop and hand over when
- All infrastructure components are healthy → `application_issue` with the evidence, or `no_issue_found` if nothing is wrong.
- The failing dependency is outside AWS → `outside_catalogue`.
- Components cannot be identified even after asking the caller → `root_cause_unknown`.
