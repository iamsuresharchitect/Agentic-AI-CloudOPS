import json

import pytest

aws_cdk = pytest.importorskip("aws_cdk")
from aws_cdk import App  # noqa: E402
from aws_cdk.assertions import Match, Template  # noqa: E402

from infra.agent_stack import AgentStack  # noqa: E402


@pytest.fixture(scope="module")
def template(request):
    settings = {
        "accounts": {"Build": "111111111111", "Dev": "222222222222", "QA": "222222222222", "Prod": "333333333333"},
        "regions": ["us-east-1"], "snow_instance_url": "https://dev0.service-now.com",
        "allowed_services": ["nginx"], "allowed_instance_types": ["t3.small"],
        "cleanup_path_sets": {"linux_logs": []}}
    app = App(context={"servicenow_egress_cidrs": "203.0.113.0/24"})
    stack = AgentStack(app, "CloudOpsAgent", settings=settings, code_path="src",
                       env={"account": "111111111111", "region": "us-east-1"})
    return Template.from_stack(stack)


def _functions(t):
    return t.find_resources("AWS::Lambda::Function")


def test_only_execute_lambda_uses_executor_role(template):
    roles = template.find_resources("AWS::IAM::Role")
    executor = [k for k, r in roles.items() if r["Properties"].get("RoleName") == "CloudOpsExecutorRole"]
    assert len(executor) == 1
    users = [f["Properties"]["Handler"] for f in _functions(template).values()
             if f["Properties"]["Role"] == {"Fn::GetAtt": [executor[0], "Arn"]}]
    assert users == ["cloudops.handlers.execute.handler"]


def test_kill_switch_defaults_off(template):
    template.has_resource_properties("AWS::SSM::Parameter", {"Name": "/cloudops/execution_enabled", "Value": "false"})


def test_state_machine_approval_waits_for_token_with_ttl(template):
    sm = next(iter(template.find_resources("AWS::StepFunctions::StateMachine").values()))
    definition = json.dumps(sm["Properties"]["DefinitionString"])
    assert "lambda:invoke.waitForTaskToken" in definition
    assert '\\"TimeoutSeconds\\":14400' in definition  # 240 minutes
    assert '\\"TimeoutSeconds\\":7200' in definition   # clarification 120 minutes
    assert "Yielded" in definition and "States.Timeout" in definition


def test_waf_attached_to_api(template):
    template.resource_count_is("AWS::WAFv2::WebACLAssociation", 1)
    template.has_resource_properties("AWS::WAFv2::IPSet", {"Addresses": ["203.0.113.0/24"]})
    template.has_resource_properties("AWS::WAFv2::WebACL", {"DefaultAction": {"Block": {}}})


def test_bedrock_only_for_agent_role(template):
    policies = template.find_resources("AWS::IAM::Policy")
    holders = [p["Properties"]["Roles"] for p in policies.values() if "bedrock:InvokeModel" in json.dumps(p)]
    assert len(holders) == 1 and "Executor" not in json.dumps(holders)


def test_agent_role_cannot_assume_fix_role(template):
    for p in template.find_resources("AWS::IAM::Policy").values():
        doc = json.dumps(p)
        if "CloudOpsAgentFix" in doc:
            assert "Executor" in json.dumps(p["Properties"]["Roles"])


def test_transcript_bucket_blocks_public_and_encrypts(template):
    template.has_resource_properties("AWS::S3::Bucket", {
        "PublicAccessBlockConfiguration": Match.object_like({"BlockPublicAcls": True}),
        "BucketEncryption": Match.any_value()})


def test_api_has_intake_and_approval_routes(template):
    paths = {r["Properties"]["PathPart"] for r in template.find_resources("AWS::ApiGateway::Resource").values()}
    assert paths == {"intake", "approval"}


def _states(template):
    sm = next(iter(template.find_resources("AWS::StepFunctions::StateMachine").values()))
    parts = sm["Properties"]["DefinitionString"]["Fn::Join"][1]
    text = "".join(p if isinstance(p, str) else "X" for p in parts)
    return json.loads(text)["States"]


def test_execute_is_never_retried(template):
    assert "Retry" not in _states(template)["Execute"]


def test_blocked_execution_has_its_own_closeout(template):
    choice = _states(template)["Verified?"]
    targets = {c["Next"] for c in choice["Choices"]} | {choice["Default"]}
    assert {"Closeout_resolve", "Closeout_blocked", "Closeout_verify_failed"} == targets


def test_unanswered_question_closes_out_with_reason(template):
    catches = {tuple(c["ErrorEquals"]): c["Next"] for c in _states(template)["AskCaller"]["Catch"]}
    assert catches[("States.Timeout",)] == "Closeout_no_answer"


def test_closeouts_retry(template):
    for name, s in _states(template).items():
        if name.startswith("Closeout_"):
            assert any("States.ALL" in r["ErrorEquals"] for r in s.get("Retry", [])), name


def test_failed_executions_are_handed_over(template):
    template.has_resource_properties("AWS::Events::Rule", {"EventPattern": Match.object_like({
        "source": ["aws.states"],
        "detail": Match.object_like({"status": ["FAILED", "TIMED_OUT", "ABORTED"]})})})
    handlers = [f["Properties"]["Handler"] for f in _functions(template).values()]
    assert "cloudops.handlers.execution_failed.handler" in handlers
