---
id: ecs-crash-loop
title: ECS service tasks crash looping or not reaching desired count
services: [ecs]
symptoms: ["application down", "containers restarting", "service unavailable", "503"]
actions: [ecs.force_new_deployment, ecs.set_desired_count]
---
## Checks
1. `ecs_service_status`: running vs desired, deployment rollout state, service events, stopped task reasons and exit codes.
2. Exit code 137 / "OutOfMemoryError" → memory limit; "CannotPullContainerError" → image or registry problem; "Essential container exited" with code 1 → application error.
3. `logs_query` on the service's log group for errors around the stop times.
4. `recent_changes` for a new task definition or deployment.

## Likely causes
- Application error on start (bad config, missing secret) after a deployment.
- Container killed for exceeding its memory limit.
- Image tag missing or registry unreachable.
- Tasks healthy but desired count too low for load.

## Recommended action
- Tasks stuck after a transient dependency outage that has since recovered → `ecs.force_new_deployment`.
- Service healthy but CPU/memory saturated across tasks and running == desired → `ecs.set_desired_count` (bounded increase).

## Stop and hand over when
- Stopped reason shows an application error or bad configuration in the new task definition → `application_issue` (recommend rolling back the deployment; rollback automation is Phase 2).
- OutOfMemoryError: memory limits are in the task definition → `outside_catalogue`.
- CannotPullContainerError → `outside_catalogue` (image/registry fix needed).
