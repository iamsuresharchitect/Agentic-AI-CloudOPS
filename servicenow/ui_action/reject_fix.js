/**
 * UI Action: Reject fix
 *   Table: incident   Form button: true   Action name: cloudops_reject_fix   Show update: true
 *   Condition: new CloudOpsAgentApi().isTechOps() && new CloudOpsAgentApi().hasPendingFix(current.getUniqueValue())
 */
if (new CloudOpsAgentApi().decide(current, 'rejected')) {
    gs.addInfoMessage('Fix rejected. The incident is handed back to TechOPS with the agent findings.');
}
action.setRedirectURL(current);
