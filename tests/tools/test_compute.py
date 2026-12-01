from datetime import datetime, timezone

from cloudops.tools.compute import ec2_console_output, ec2_describe, elb_target_health, security_group_rules
from tests.conftest import BUILD_ACCT
from tests.tools.conftest import make_instance

R = "us-east-1"


def test_ec2_describe_returns_documented_keys(aws, fake_ssm):
    inst = make_instance(aws, BUILD_ACCT, R, {"Name": "web"})
    out = ec2_describe(aws, BUILD_ACCT, R, inst["InstanceId"])
    for k in ("state", "state_reason", "instance_type", "platform", "launch_time", "system_status",
              "instance_status", "ssm_ping_status", "volumes", "security_group_ids", "iam_instance_profile", "tags"):
        assert k in out
    assert out["state"] == "running" and out["platform"] == "linux" and out["tags"]["Name"] == "web"


def test_ssm_unmanaged_instance_reported(aws, fake_ssm):
    inst = make_instance(aws, BUILD_ACCT, R)
    assert ec2_describe(aws, BUILD_ACCT, R, inst["InstanceId"])["ssm_ping_status"] == "NotManaged"


def test_windows_platform_detected(aws, fake_ssm, monkeypatch):
    inst = make_instance(aws, BUILD_ACCT, R)
    import cloudops.tools.compute as c
    real = c._describe_instance
    monkeypatch.setattr(c, "_describe_instance", lambda ec2, iid: {**real(ec2, iid), "Platform": "windows"})
    assert ec2_describe(aws, BUILD_ACCT, R, inst["InstanceId"])["platform"] == "windows"


def test_stopped_instance_state_reason(aws, fake_ssm):
    inst = make_instance(aws, BUILD_ACCT, R)
    aws.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[inst["InstanceId"]])
    out = ec2_describe(aws, BUILD_ACCT, R, inst["InstanceId"])
    assert out["state"] == "stopped" and out["system_status"] == "not-applicable"


def test_console_output_is_bounded(aws):
    inst = make_instance(aws, BUILD_ACCT, R)
    out = ec2_console_output(aws, BUILD_ACCT, R, inst["InstanceId"])
    assert len(out["output"]) <= 4000


def test_security_group_rules(aws):
    ec2 = aws.read_client("ec2", BUILD_ACCT, R)
    vpc = ec2.describe_vpcs()["Vpcs"][0]["VpcId"]
    sg = ec2.create_security_group(GroupName="web", Description="d", VpcId=vpc)["GroupId"]
    ec2.authorize_security_group_ingress(GroupId=sg, IpPermissions=[
        {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}])
    out = security_group_rules(aws, BUILD_ACCT, R, [sg])
    assert out["groups"][0]["inbound"][0]["from_port"] == 443


def test_elb_target_health(aws):
    inst = make_instance(aws, BUILD_ACCT, R)
    ec2 = aws.read_client("ec2", BUILD_ACCT, R)
    elb = aws.read_client("elbv2", BUILD_ACCT, R)
    vpc = ec2.describe_vpcs()["Vpcs"][0]["VpcId"]
    tg = elb.create_target_group(Name="tg", Protocol="HTTP", Port=80, VpcId=vpc)["TargetGroups"][0]["TargetGroupArn"]
    elb.register_targets(TargetGroupArn=tg, Targets=[{"Id": inst["InstanceId"]}])
    out = elb_target_health(aws, BUILD_ACCT, R, tg)
    assert out["targets"][0]["id"] == inst["InstanceId"] and "state" in out["targets"][0]


def test_ssm_online_instance_reported(aws, fake_ssm):
    inst = make_instance(aws, BUILD_ACCT, R)
    fake_ssm.ping[inst["InstanceId"]] = "Online"
    assert ec2_describe(aws, BUILD_ACCT, R, inst["InstanceId"])["ssm_ping_status"] == "Online"
