# ServiceNow setup for the CloudOps agent

Works on any instance, including a Personal Developer Instance (PDI). Uses only tables, fields, system properties,
a Script Include, a Business Rule and UI Actions. Flow Designer, IntegrationHub and a MID Server are **not** needed.

Do the steps in an update set named **CloudOps Agent** so you can export it to `servicenow/update-set.xml` when done.

## 1. Group and integration user

1. Make sure the group **TechOPS Server Engineer Team** exists (User Administration → Groups) and has its engineers.
2. Create role `u_cloudops_integration` (System Security → Roles).
3. Create user `cloudops.agent` (User Administration → Users): Web service access only = true; roles `itil` and
   `u_cloudops_integration`.

## 2. OAuth client for the agent

System OAuth → Application Registry → New → *Create an OAuth API endpoint for external clients*.
- Name: `CloudOps Agent`. Note the **Client ID** and **Client Secret**.
- Enable the client-credentials grant for this client and set its **OAuth Application User** to `cloudops.agent`
  (property `glide.oauth.inbound.client.credential.grant_type.enabled` = true on Washington DC and later).
- Store them in AWS Secrets Manager secret `cloudops/servicenow` as `{"client_id": "...", "client_secret": "..."}`.

## 3. Incident fields

On the incident table (System Definition → Tables → incident → New column):
- `u_application` — String (100), label **Application**. Values must match the AWS `Application` tag.
- `u_environment` — Choice, label **Environment**, choices `Build`, `Dev`, `QA`, `Prod` (values exactly as written).

Add both to the incident form (Configure → Form Layout).

## 4. Proposed-fix table

Create table `u_cloudops_proposed_fix` (label **CloudOps Proposed Fix**), not extending another table:

| Column | Type | Notes |
|---|---|---|
| u_incident | Reference → incident | |
| u_proposal_id | String (64) | |
| u_actions | String (4000) | JSON |
| u_action_hash | String (64) | |
| u_risk | String (16) | |
| u_impact | String (4000) | |
| u_rollback | String (4000) | |
| u_status | Choice | pending, approved, rejected, expired, withdrawn, executed, failed |
| u_approver | Reference → sys_user | |
| u_decided_at | Date/Time | |

ACLs: `u_cloudops_proposed_fix` read for `itil`; create/write for `u_cloudops_integration` and `admin`.
The UI actions run as the clicking engineer, so also grant write to members of the TechOPS group (role-based ACL with
a script `gs.getUser().isMemberOf('TechOPS Server Engineer Team')`).

Add the table as a related list on the incident form (Configure → Related Lists → CloudOps Proposed Fix → Incident).

## 5. System properties (sys_properties.list → New)

| Name | Type | Value |
|---|---|---|
| x_cloudops.intake_url | string | `https://<api-id>.execute-api.<region>.amazonaws.com/v1/intake` (CDK output) |
| x_cloudops.approval_url | string | `https://<api-id>.execute-api.<region>.amazonaws.com/v1/approval` |
| x_cloudops.hmac_secret | string, Read roles: admin | value of AWS secret `cloudops/hmac` |
| x_cloudops.techops_group | string | `TechOPS Server Engineer Team` |
| x_cloudops.trigger_category | string | `Infrastructure` |

> The HMAC secret is stored as a string property readable only by `admin` so `gs.getProperty` returns it in clear.
> If your security team requires `password2`, decrypt it in `CloudOpsAgentApi.sign` with the method your release
> supports and re-run the signature test below.

## 6. Scripts

1. **Script Include** `CloudOpsAgentApi` — paste `script_include/CloudOpsAgentApi.js`.
2. **Business Rule** `CloudOps incident outbound` — settings in the file header; paste
   `business_rule/cloudops_incident_outbound.js`.
3. **UI Actions** `Approve fix` and `Reject fix` on incident — settings in each file header; paste the scripts.

## 7. Network

Find your instance's outbound IP ranges (ServiceNow support article "IP addresses for outbound connections", or
your account team) and pass them to the AWS deploy as `-c servicenow_egress_cidrs=<cidr>,<cidr>`; the API WAF blocks
everything else.

## 8. Verify

```bash
python scripts/snow_smoke.py --instance https://devXXXX.service-now.com --user admin --password '...'
```

All lines must print `PASS`. Then, with the AWS stack deployed and execution still disabled:

1. Create an incident with Category = Infrastructure, Application = `cloudops-drill`, Environment = Build.
2. Within a minute it is assigned to `cloudops.agent` with a "Picked up" work note, followed by findings.
3. Signature check: if intake returns 401, compare `CloudOpsAgentApi.sign('{"a":1}')` output (Scripts - Background)
   with `python -c "from cloudops.security import sign; print(sign(b'{\"a\":1}', b'<secret>', now=<timestamp>))"`.

## 9. Export

Complete the update set and export it to XML (System Update Sets → Local Update Sets → Export to XML); commit it as
`servicenow/update-set.xml`.
