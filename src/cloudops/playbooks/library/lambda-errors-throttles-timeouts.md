---
id: lambda-errors-throttles-timeouts
title: Lambda errors, throttles or timeouts
services: [lambda]
symptoms: ["api errors", "function failing", "timeouts", "throttling", "429"]
actions: [lambda.remove_reserved_concurrency, lambda.set_reserved_concurrency, lambda.set_timeout, lambda.set_memory]
---
## Checks
1. `lambda_status`: errors_1h, throttles_1h, invocations_1h, duration_p95_ms_1h, timeout_s, memory_mb, reserved_concurrency.
2. `logs_query` on `/aws/lambda/<function>` for "Task timed out", "Runtime exited", stack traces.
3. `recent_changes` for code or configuration updates.

## Likely causes
- Throttles: reserved concurrency set too low (or 0).
- Timeouts: p95 duration near the configured timeout because a dependency is slow.
- Out of memory: "Runtime exited ... signal: killed" with max memory used near the limit.
- Errors from application code after a deployment.

## Recommended action
- Throttles with reserved concurrency set to 0 or very low → `lambda.remove_reserved_concurrency` (the function then
  uses the shared account pool). This is the safe default, and the only option on small accounts where AWS requires
  10 unreserved executions (for example a 10-execution account cannot reserve any).
- Throttles with a low reservation on an account with spare capacity → `lambda.set_reserved_concurrency`.
- Timeouts with p95 near the limit and no code change → `lambda.set_timeout` (max 900 s).
- Out-of-memory kills → `lambda.set_memory`.

## Stop and hand over when
- Errors are exceptions in the function code → `application_issue`.
- Account-level concurrency limit reached → `needs_vendor_support` (quota increase request).
