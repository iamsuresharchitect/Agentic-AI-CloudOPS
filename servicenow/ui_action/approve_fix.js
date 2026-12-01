/**
 * UI Action: Approve fix
 *   Table: incident   Form button: true   Action name: cloudops_approve_fix   Show update: true
 *   Condition: new CloudOpsAgentApi().isTechOps() && new CloudOpsAgentApi().hasPendingFix(current.getUniqueValue())
 */
if (new CloudOpsAgentApi().decide(current, 'approved')) {
    gs.addInfoMessage('Fix approved. The CloudOps agent will execute it and post the result in work notes.');
}
action.setRedirectURL(current);
