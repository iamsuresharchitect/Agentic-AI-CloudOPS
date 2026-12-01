"""Step Functions workflow: investigate → (ask | hand over | approve → execute) → close out."""
from __future__ import annotations

from aws_cdk import Duration
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_stepfunctions as sfn
from aws_cdk import aws_stepfunctions_tasks as tasks
from constructs import Construct

IDS = {"incident_sys_id.$": "$.incident_sys_id", "execution_name.$": "$.execution_name"}


def build(scope: Construct, fns: dict[str, lambda_.IFunction], approval_ttl_minutes: int,
          clarification_timeout_minutes: int) -> sfn.IChainable:
    def invoke(name: str, fn: str, payload: dict | None = None, retry: bool = True, **kw) -> tasks.LambdaInvoke:
        return tasks.LambdaInvoke(
            scope, name, lambda_function=fns[fn],
            payload=sfn.TaskInput.from_object(payload) if payload else sfn.TaskInput.from_json_path_at("$"),
            payload_response_only="integration_pattern" not in kw, retry_on_service_exceptions=retry, **kw)

    def closeout(mode: str, with_error: bool = False) -> tasks.LambdaInvoke:
        payload = {**IDS, "mode": mode}
        if with_error:
            payload["error.$"] = "$.error"
        task = invoke(f"Closeout_{mode}", "closeout", payload)
        task.add_retry(errors=["States.ALL"], interval=Duration.seconds(10), max_attempts=4, backoff_rate=2)
        return task

    resolve, handover = closeout("resolve"), closeout("handover")
    rejected, expired_final = closeout("rejected"), closeout("expired_final")
    verify_failed, yielded, errored = closeout("verify_failed"), closeout("yielded"), closeout("error", True)
    blocked, no_answer = closeout("blocked"), closeout("no_answer")

    def guard(task: tasks.LambdaInvoke) -> tasks.LambdaInvoke:
        task.add_catch(yielded, errors=["Yielded"], result_path="$.error")
        task.add_catch(errored, errors=["States.ALL"], result_path="$.error")
        return task

    investigate = invoke("Investigate", "investigate")
    ask = invoke("AskCaller", "ask_caller", {**IDS, "task_token": sfn.JsonPath.task_token},
                 integration_pattern=sfn.IntegrationPattern.WAIT_FOR_TASK_TOKEN,
                 task_timeout=sfn.Timeout.duration(Duration.minutes(clarification_timeout_minutes)),
                 result_path="$.reply")
    merge_reply = sfn.Pass(scope, "WithCallerReply", parameters={
        **IDS, "caller_reply.$": "$.reply.caller_reply", "attempts.$": "$.attempts"})
    approve = invoke("RequestApproval", "request_approval", {**IDS, "task_token": sfn.JsonPath.task_token},
                     integration_pattern=sfn.IntegrationPattern.WAIT_FOR_TASK_TOKEN,
                     task_timeout=sfn.Timeout.duration(Duration.minutes(approval_ttl_minutes)),
                     result_path="$.approval")
    mark_expired = invoke("MarkExpired", "mark_expired")
    execute = invoke("Execute", "execute", retry=False)  # never re-run an approved change automatically

    for t in (investigate, execute, mark_expired):
        guard(t)
    ask.add_catch(yielded, errors=["Yielded"], result_path="$.error")
    ask.add_catch(no_answer, errors=["States.Timeout"], result_path="$.error")
    ask.add_catch(errored, errors=["States.ALL"], result_path="$.error")
    retry_or_stop = sfn.Choice(scope, "ReInvestigateOnce?") \
        .when(sfn.Condition.number_less_than("$.attempts", 2), mark_expired.next(investigate)) \
        .otherwise(expired_final)
    approve.add_catch(yielded, errors=["Yielded"], result_path="$.error")
    approve.add_catch(retry_or_stop, errors=["States.Timeout"], result_path="$.error")
    approve.add_catch(errored, errors=["States.ALL"], result_path="$.error")

    executed = sfn.Choice(scope, "Verified?") \
        .when(sfn.Condition.boolean_equals("$.ok", True), resolve)         .when(sfn.Condition.string_equals("$.stage", "blocked"), blocked).otherwise(verify_failed)
    decision = sfn.Choice(scope, "Approved?") \
        .when(sfn.Condition.string_equals("$.approval.decision", "approved"), execute.next(executed)) \
        .otherwise(rejected)
    outcome = sfn.Choice(scope, "Outcome?") \
        .when(sfn.Condition.string_equals("$.outcome", "needs_info"), ask.next(merge_reply.next(investigate))) \
        .when(sfn.Condition.string_equals("$.outcome", "fix_proposed"), approve.next(decision)) \
        .otherwise(handover)
    return investigate.next(outcome)
