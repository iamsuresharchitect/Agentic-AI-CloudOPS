"""Agent account stack: API, workflow, Lambdas, state, secrets, kill switch."""
from __future__ import annotations

import json

from aws_cdk import Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigateway as apigw
from aws_cdk import aws_dynamodb as ddb
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as targets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_secretsmanager as sm
from aws_cdk import aws_ssm as ssm
from aws_cdk import aws_stepfunctions as sfn
from aws_cdk import aws_wafv2 as waf
from constructs import Construct

from infra import state_machine

AGENT_ROLE = "CloudOpsAgentRole"
EXECUTOR_ROLE = "CloudOpsExecutorRole"
KILL_SWITCH = "/cloudops/execution_enabled"


class AgentStack(Stack):
    def __init__(self, scope: Construct, cid: str, *, settings: dict, code_path: str = "build/lambda", **kw):
        super().__init__(scope, cid, **kw)
        target_accounts = sorted(set(settings["accounts"].values()))
        model_id = settings.get("model_id", "us.amazon.nova-2-lite-v1:0")
        bedrock_region = settings.get("bedrock_region", "us-east-1")
        approval_ttl = settings.get("approval_ttl_minutes", 240)
        clarification = settings.get("clarification_timeout_minutes", 120)

        table = ddb.Table(self, "State", partition_key=ddb.Attribute(name="pk", type=ddb.AttributeType.STRING),
                          billing_mode=ddb.BillingMode.PAY_PER_REQUEST, time_to_live_attribute="expires_at",
                          point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(
                              point_in_time_recovery_enabled=True),
                          removal_policy=RemovalPolicy.RETAIN)
        bucket = s3.Bucket(self, "Transcripts", encryption=s3.BucketEncryption.S3_MANAGED,
                           block_public_access=s3.BlockPublicAccess.BLOCK_ALL, enforce_ssl=True,
                           lifecycle_rules=[s3.LifecycleRule(expiration=Duration.days(90))],
                           removal_policy=RemovalPolicy.RETAIN)
        snow_secret = sm.Secret(self, "ServiceNowSecret", secret_name="cloudops/servicenow",
                                description="JSON {client_id, client_secret} for the ServiceNow OAuth client")
        hmac_secret = sm.Secret(self, "HmacSecret", secret_name="cloudops/hmac",
                                generate_secret_string=sm.SecretStringGenerator(exclude_punctuation=True,
                                                                                password_length=48))
        kill = ssm.StringParameter(self, "KillSwitch", parameter_name=KILL_SWITCH, string_value="false",
                                   description="'true' allows approved fixes to execute")

        config = json.dumps({**settings, "state_table": table.table_name, "transcript_bucket": bucket.bucket_name,
                             "snow_secret_arn": snow_secret.secret_arn, "hmac_secret_arn": hmac_secret.secret_arn})

        agent_role = iam.Role(self, "AgentRole", role_name=AGENT_ROLE,
                              assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
                              managed_policies=[iam.ManagedPolicy.from_aws_managed_policy_name(
                                  "service-role/AWSLambdaBasicExecutionRole")])
        executor_role = iam.Role(self, "ExecutorRole", role_name=EXECUTOR_ROLE,
                                 assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
                                 managed_policies=[iam.ManagedPolicy.from_aws_managed_policy_name(
                                     "service-role/AWSLambdaBasicExecutionRole")])
        for role in (agent_role, executor_role):
            table.grant_read_write_data(role)
            snow_secret.grant_read(role)
            hmac_secret.grant_read(role)
        bucket.grant_put(agent_role)
        agent_role.add_to_policy(iam.PolicyStatement(
            actions=["sts:AssumeRole"],
            resources=[f"arn:aws:iam::{a}:role/CloudOpsAgentReadOnly" for a in target_accounts]))
        executor_role.add_to_policy(iam.PolicyStatement(
            actions=["sts:AssumeRole"],
            resources=[f"arn:aws:iam::{a}:role/{r}" for a in target_accounts
                       for r in ("CloudOpsAgentReadOnly", "CloudOpsAgentFix")]))
        foundation = model_id.split(".", 1)[1] if model_id.split(".", 1)[0] in ("us", "eu", "apac", "global") else model_id
        agent_role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            resources=[f"arn:aws:bedrock:{bedrock_region}:{self.account}:inference-profile/{model_id}",
                       f"arn:aws:bedrock:*::foundation-model/{foundation}"]))
        kill.grant_read(executor_role)

        code = lambda_.Code.from_asset(code_path)
        env = {"CLOUDOPS_CONFIG": config}

        def fn(name: str, role: iam.IRole, timeout: int = 30) -> lambda_.Function:
            return lambda_.Function(self, f"Fn_{name}", runtime=lambda_.Runtime.PYTHON_3_12, code=code, role=role,
                                    handler=f"cloudops.handlers.{name}.handler", timeout=Duration.seconds(timeout),
                                    memory_size=512, environment=env)

        fns = {n: fn(n, agent_role, 900 if n == "investigate" else 60)
               for n in ("investigate", "ask_caller", "request_approval", "mark_expired", "closeout")}
        fns["execute"] = fn("execute", executor_role, 900)
        intake_fn, approval_fn = fn("intake", agent_role), fn("approval_callback", agent_role)

        machine = sfn.StateMachine(self, "Workflow", state_machine_name="cloudops-incident",
                                   definition_body=sfn.DefinitionBody.from_chainable(state_machine.build(
                                       self, fns, approval_ttl, clarification)),
                                   timeout=Duration.days(3))
        # Grant by name, not by reference: a reference would create a role -> machine -> lambda -> role cycle.
        sm_arn = f"arn:aws:states:{self.region}:{self.account}:stateMachine:cloudops-incident"
        agent_role.add_to_policy(iam.PolicyStatement(actions=["states:StartExecution"], resources=[sm_arn]))
        agent_role.add_to_policy(iam.PolicyStatement(
            actions=["states:SendTaskSuccess", "states:SendTaskFailure", "states:SendTaskHeartbeat"], resources=["*"]))
        intake_fn.add_environment("STATE_MACHINE_ARN", machine.state_machine_arn)

        # Any execution that dies (unhandled failure, 3-day timeout, manual abort) hands the ticket to TechOPS.
        failed_fn = fn("execution_failed", agent_role)
        events.Rule(self, "WorkflowEnded", event_pattern=events.EventPattern(
            source=["aws.states"], detail_type=["Step Functions Execution Status Change"],
            detail={"status": ["FAILED", "TIMED_OUT", "ABORTED"], "stateMachineArn": [machine.state_machine_arn]}),
            targets=[targets.LambdaFunction(failed_fn, retry_attempts=4)])

        api = apigw.RestApi(self, "Api", rest_api_name="cloudops-agent",
                            deploy_options=apigw.StageOptions(stage_name="v1", throttling_rate_limit=20,
                                                              throttling_burst_limit=40))
        api.root.add_resource("intake").add_method("POST", apigw.LambdaIntegration(intake_fn))
        api.root.add_resource("approval").add_method("POST", apigw.LambdaIntegration(approval_fn))

        cidrs = [c.strip() for c in str(self.node.try_get_context("servicenow_egress_cidrs") or "").split(",") if c.strip()]
        if not cidrs:
            raise ValueError("context servicenow_egress_cidrs is required (ServiceNow instance egress IP ranges)")
        ipset = waf.CfnIPSet(self, "ServiceNowIps", addresses=cidrs, ip_address_version="IPV4", scope="REGIONAL")
        acl = waf.CfnWebACL(
            self, "ApiAcl", scope="REGIONAL", default_action=waf.CfnWebACL.DefaultActionProperty(block={}),
            visibility_config=waf.CfnWebACL.VisibilityConfigProperty(
                cloud_watch_metrics_enabled=True, metric_name="cloudops-api", sampled_requests_enabled=True),
            rules=[waf.CfnWebACL.RuleProperty(
                name="allow-servicenow", priority=0, action=waf.CfnWebACL.RuleActionProperty(allow={}),
                statement=waf.CfnWebACL.StatementProperty(ip_set_reference_statement={"arn": ipset.attr_arn}),
                visibility_config=waf.CfnWebACL.VisibilityConfigProperty(
                    cloud_watch_metrics_enabled=True, metric_name="allow-servicenow", sampled_requests_enabled=True))])
        waf.CfnWebACLAssociation(self, "ApiAclAssociation", web_acl_arn=acl.attr_arn,
                                 resource_arn=api.deployment_stage.stage_arn)
