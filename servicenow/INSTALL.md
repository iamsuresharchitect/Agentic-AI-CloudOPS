# ServiceNow setup for the CloudOps agent

The ServiceNow steps now live in **[`docs/SETUP.md`](../docs/SETUP.md), section 9**. That version was tested on the
Australia release: Internal Integration User, the new Inbound Integration Experience OAuth client with the
`useraccount` scope, the proposed-fix table and its role, properties, scripts and form layout.

The scripts to paste are in this folder:

- `script_include/CloudOpsAgentApi.js`
- `business_rule/cloudops_incident_outbound.js`
- `ui_action/approve_fix.js` and `ui_action/reject_fix.js`

`scripts/snow_smoke.py` (admin basic auth) is optional; `scripts/snow_check_agent.py` checks the agent's own OAuth
access and is the recommended check.
