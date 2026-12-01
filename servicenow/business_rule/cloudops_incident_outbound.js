/**
 * Business Rule: CloudOps incident outbound
 *   Table: incident   When: after   Insert: true   Update: true   Order: 1000   Advanced: true
 *   Condition (leave blank; logic below)
 * Sends {event, sys_id} to the CloudOps agent. The agent re-reads the incident itself.
 */
(function executeRule(current, previous /*null when async*/) {
    var agentUser = 'cloudops.agent';
    if (gs.getUserName() == agentUser) {
        return; // ignore the agent's own updates
    }
    var api = new CloudOpsAgentApi();
    var trigger = gs.getProperty('x_cloudops.trigger_category', 'Infrastructure');
    var evt = null;

    if (current.operation() == 'insert') {
        if (current.getValue('category') == trigger) {
            evt = 'incident.created';
        }
    } else if (current.comments.changes() && gs.getUserID() == current.getValue('caller_id')) {
        evt = 'caller.replied';
    } else if (current.assigned_to.changes() || current.category.changes()) {
        evt = 'incident.updated';
    }
    if (evt) {
        api.sendIncidentEvent(evt, current.getUniqueValue());
    }
})(current, previous);
