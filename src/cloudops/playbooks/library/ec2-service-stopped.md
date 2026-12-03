---
id: ec2-service-stopped
title: Service stopped or failed on EC2 (Linux or Windows)
services: [ec2]
symptoms: ["website down", "application not responding", "service stopped", "port not listening"]
actions: [ec2.restart_service, ec2.start]
---
## Checks
1. `ec2_describe`: the instance is running, status checks ok, SSM Online. The instance tag `Services` (if present) lists the services that should be running.
2. `run_diagnostic` service_status for each expected service (nginx, httpd, W3SVC, ...).
3. Read the service's recent log lines in the diagnostic output for the reason it stopped (crash, config error, port in use, dependency).
4. Behind a load balancer: `elb_target_health` to confirm targets are failing health checks.

## Likely causes
- Service crashed and was not restarted automatically.
- Service stopped by a person or a patching reboot that left it in manual start mode.
- Service fails on start because of a config error or a missing dependency.

## Recommended action
- Instance is stopped → `ec2.start` (see ec2-instance-down).
- Allowlisted service is stopped or failed and logs do not show a config or code error → `ec2.restart_service`.

## Stop and hand over when
- Service logs show a configuration error, missing file or failed dependency (it will fail again) → `application_issue`.
- Service is not on the allowlist → `outside_catalogue`.
- SSM is offline, so the service state cannot be checked → `insufficient_access`.
- The service was restarted by the agent in the last 24h and failed again → `risk_too_high`.
