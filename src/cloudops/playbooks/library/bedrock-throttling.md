---
id: bedrock-throttling
title: Bedrock throttling or model errors
services: [bedrock]
symptoms: ["ai feature failing", "bedrock throttling", "ThrottlingException", "model errors"]
actions: []
---
## Checks
1. `bedrock_usage` for the model: invocations, throttles, client and server errors in the last hour.
2. `logs_query` on the calling application's log group for ThrottlingException / ValidationException / AccessDenied.
3. `health_events` for Bedrock in the region.

## Likely causes
- Requests per minute or tokens per minute above the account quota.
- Model access not enabled or wrong model id / inference profile.
- Regional Bedrock service event.

## Recommended action
- No automated fix: diagnose and explain only. Recommend client retries with backoff, a cross-Region inference profile, or a quota increase.

## Stop and hand over when
- Throttles exceed quota → `needs_vendor_support` (Service Quotas increase request).
- AccessDenied / model not enabled → `insufficient_access`.
- ValidationException from the request payload → `application_issue`.
