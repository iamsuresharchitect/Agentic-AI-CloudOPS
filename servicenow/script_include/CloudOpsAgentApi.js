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

    post: function (endpoint, payload) {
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
        rm.executeAsync(); // never block the user's transaction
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

    /** decision: 'approved' | 'rejected'. Returns true if a pending fix was decided. */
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
        fix.setValue('u_status', decision);
        fix.setValue('u_approver', gs.getUserID());
        fix.setValue('u_decided_at', new GlideDateTime());
        fix.update();
        this.post(gs.getProperty('x_cloudops.approval_url'), {
            incident_sys_id: incident.getUniqueValue(),
            proposal_sys_id: fix.getUniqueValue(),
            proposal_id: fix.getValue('u_proposal_id'),
            decision: decision,
            action_hash: fix.getValue('u_action_hash'),
            approver_sys_id: gs.getUserID()
        });
        incident.work_notes = 'CloudOps proposed fix ' + fix.getValue('u_proposal_id') + ' ' + decision +
            ' by ' + gs.getUserDisplayName() + '.';
        incident.update();
        return true;
    },

    type: 'CloudOpsAgentApi'
};
