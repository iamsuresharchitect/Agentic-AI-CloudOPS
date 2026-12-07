/**
 * UI Action: Re-investigate
 *   Table: incident   Form button: true   Action name: cloudops_reinvestigate   Show update: true
 *   Condition: new CloudOpsAgentApi().isTechOps() && !new CloudOpsAgentApi().hasPendingFix(current.getUniqueValue()) && current.getValue('category') == gs.getProperty('x_cloudops.trigger_category', 'Infrastructure')
 * Starts a fresh read-only investigation, e.g. after a hand-over or when the situation has changed.
 * The agent refuses (and says why) while it is still working on the incident.
 */
new CloudOpsAgentApi().reinvestigate(current);
action.setRedirectURL(current);
