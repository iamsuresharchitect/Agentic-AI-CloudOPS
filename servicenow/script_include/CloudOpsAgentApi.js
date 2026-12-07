/**
 * Script Include: CloudOpsAgentApi  (Accessible from: This application scope; Client callable: false)
 * Signs and sends events to the CloudOps agent API, and records TechOPS decisions on proposed fixes.
 *
 * Signature: X-CloudOps-Signature: sha256=<base64 HMAC-SHA256(secret, "<timestamp>.<body>")>
 *            X-CloudOps-Timestamp: <unix seconds>
 * Must match src/cloudops/security.py.
 */
var CloudOpsAgentApi = Class.create();
CloudOpsAgentApi.prototype = {
    initialize: function () {
        this.FIX_TABLE = 'u_cloudops_proposed_fix';
    },

    sign: function (body) {
        var ts = '' + Math.floor(new GlideDateTime().getNumericValue() / 1000);
        var key = GlideStringUtil.base64Encode(gs.getProperty('x_cloudops.hmac_secret'));
        var mac = new GlideCertificateEncryption().generateMac(key, 'HmacSHA256', ts + '.' + body);
        return { timestamp: ts, signature: 'sha256=' + mac };
    },

    _request: function (endpoint, payload) {
        var body = JSON.stringify(payload);
        var s = this.sign(body);
        var rm = new sn_ws.RESTMessageV2();
        rm.setHttpMethod('post');
        rm.setEndpoint(endpoint);
        rm.setRequestHeader('Content-Type', 'application/json');
        rm.setRequestHeader('X-CloudOps-Timestamp', s.timestamp);
        rm.setRequestHeader('X-CloudOps-Signature', s.signature);
        rm.setRequestBody(body);
        rm.setHttpTimeout(10000);
        return rm;
    },

    /** Fire-and-forget (Business Rule events): never block the user's transaction. */
    post: function (endpoint, payload) {
        this._request(endpoint, payload).executeAsync();
    },

    /** Synchronous (approval clicks): the engineer must see whether AWS accepted the decision. */
    postSync: function (endpoint, payload) {
        try {
            var resp = this._request(endpoint, payload).execute();
            return { status: resp.getStatusCode(), body: resp.getBody() };
        } catch (e) {
            return { status: 0, body: '' + e };
        }
    },

    sendIncidentEvent: function (eventName, incidentSysId) {
        this.post(gs.getProperty('x_cloudops.intake_url'), { event: eventName, sys_id: incidentSysId });
    },

    isTechOps: function () {
        return gs.getUser().isMemberOf(gs.getProperty('x_cloudops.techops_group', 'TechOPS Server Engineer Team'));
    },

    pendingFix: function (incidentSysId) {
        var gr = new GlideRecord(this.FIX_TABLE);
        gr.addQuery('u_incident', incidentSysId);
        gr.addQuery('u_status', 'pending');
        gr.orderByDesc('sys_created_on');
        gr.setLimit(1);
        gr.query();
        return gr.next() ? gr : null;
    },

    hasPendingFix: function (incidentSysId) {
        return this.pendingFix(incidentSysId) != null;
    },

    /** decision: 'approved' | 'rejected'. Returns true only if the agent API accepted the decision. */
    decide: function (incident, decision) {
        if (!this.isTechOps()) {
            gs.addErrorMessage('Only the TechOPS Server Engineer Team can approve or reject CloudOps fixes.');
            return false;
        }
        var fix = this.pendingFix(incident.getUniqueValue());
        if (!fix) {
            gs.addErrorMessage('There is no pending CloudOps fix on this incident.');
            return false;
        }
        var resp = this.postSync(gs.getProperty('x_cloudops.approval_url'), {
            incident_sys_id: incident.getUniqueValue(),
            proposal_sys_id: fix.getUniqueValue(),
            proposal_id: fix.getValue('u_proposal_id'),
            decision: decision,
            action_hash: fix.getValue('u_action_hash'),
            approver_sys_id: gs.getUserID()
        });
        if (resp.status == 409) {
            // The agent no longer waits for this proposal (expired, withdrawn or already decided).
            fix.setValue('u_status', 'expired');
            fix.update();
            gs.addErrorMessage('This proposed fix is no longer pending in the CloudOps agent; nothing was changed.');
            return false;
        }
        if (resp.status != 200) {
            gs.addErrorMessage('The CloudOps agent did not accept the ' + decision + ' (HTTP ' + resp.status +
                '). The fix is still pending; try again or contact the CloudOps admin.');
            return false;
        }
        fix.setValue('u_status', decision);
        fix.setValue('u_approver', gs.getUserID());
        fix.setValue('u_decided_at', new GlideDateTime());
        fix.update();
        incident.work_notes = 'CloudOps proposed fix ' + fix.getValue('u_proposal_id') + ' ' + decision +
            ' by ' + gs.getUserDisplayName() + '.';
        incident.update();
        return true;
    },

    /** TechOPS "Re-investigate" button: ask the agent for a fresh read-only investigation. */
    reinvestigate: function (incident) {
        if (!this.isTechOps()) {
            gs.addErrorMessage('Only the TechOPS Server Engineer Team can request a CloudOps re-investigation.');
            return false;
        }
        if (this.hasPendingFix(incident.getUniqueValue())) {
            gs.addErrorMessage('A CloudOps fix is waiting for a decision. Approve or reject it first.');
            return false;
        }
        var resp = this.postSync(gs.getProperty('x_cloudops.intake_url'), {
            event: 'incident.reinvestigate',
            sys_id: incident.getUniqueValue(),
            requested_by: gs.getUserID()
        });
        if (resp.status == 202) {
            gs.addInfoMessage('The CloudOps agent started a new investigation. Findings will appear in work notes.');
            return true;
        }
        var reason = '';
        try { reason = JSON.parse(resp.body).error || ''; } catch (e) { reason = ''; }
        if (resp.status == 409) {
            gs.addErrorMessage('The CloudOps agent is still working on this incident: ' + reason);
        } else {
            gs.addErrorMessage('The CloudOps agent did not start a re-investigation (HTTP ' + resp.status + ') ' + reason);
        }
        return false;
    },

    type: 'CloudOpsAgentApi'
};
