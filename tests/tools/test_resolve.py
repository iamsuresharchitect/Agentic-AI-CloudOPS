from cloudops.models import Environment
from cloudops.tools.resolve import resolve_resources
from tests.conftest import BUILD_ACCT, DEVQA_ACCT, PROD_ACCT
from tests.tools.conftest import make_instance

APP = {"Application": "billing", "Environment": "Build"}


def test_resolves_by_application_and_environment_across_regions(aws, settings):
    make_instance(aws, BUILD_ACCT, "us-east-1", APP)
    make_instance(aws, BUILD_ACCT, "ap-southeast-1", APP)
    make_instance(aws, BUILD_ACCT, "us-east-1", {"Application": "other", "Environment": "Build"})
    r = resolve_resources(aws, settings, "billing", Environment.BUILD, [])
    assert {x.region for x in r.resources} == {"us-east-1", "ap-southeast-1"}
    assert all(x.service == "ec2" and x.tags["Application"] == "billing" for x in r.resources)


def test_tag_search_only_in_environment_account(aws, settings):
    r = resolve_resources(aws, settings, "billing", Environment.QA, [])
    assert all(pair.startswith(DEVQA_ACCT) for pair in r.searched)


def test_instance_id_resolves(aws, settings):
    inst = make_instance(aws, BUILD_ACCT, "ap-southeast-1", APP)
    r = resolve_resources(aws, settings, None, Environment.BUILD, [inst["InstanceId"]])
    assert [x.arn.split("/")[-1] for x in r.resources] == [inst["InstanceId"]]


def test_identifier_without_environment_never_searches_prod(aws, settings):
    r = resolve_resources(aws, settings, None, None, ["i-0123456789abcdef0"])
    assert r.searched and all(not pair.startswith(PROD_ACCT) for pair in r.searched)
    assert {p.split("/")[0] for p in r.searched} == {BUILD_ACCT, DEVQA_ACCT}


def test_private_ip_resolves_instance(aws, settings):
    inst = make_instance(aws, BUILD_ACCT, "us-east-1", APP)
    r = resolve_resources(aws, settings, None, None, [inst["PrivateIpAddress"]])
    assert r.resources[0].arn.endswith(inst["InstanceId"])


def test_name_tag_resolves_instance(aws, settings):
    inst = make_instance(aws, BUILD_ACCT, "us-east-1", {**APP, "Name": "billing-web-01"})
    r = resolve_resources(aws, settings, None, Environment.BUILD, ["billing-web-01"])
    assert r.resources[0].arn.endswith(inst["InstanceId"]) and r.resources[0].name == "billing-web-01"


def test_untagged_match_is_reported(aws, settings):
    inst = make_instance(aws, BUILD_ACCT, "us-east-1", {"Name": "legacy-box"})
    r = resolve_resources(aws, settings, None, Environment.BUILD, [inst["InstanceId"]])
    assert r.untagged == [r.resources[0].arn]


def test_nothing_found_returns_empty_not_error(aws, settings):
    r = resolve_resources(aws, settings, "nope", Environment.BUILD, [])
    assert r.resources == [] and r.untagged == []


def test_same_resource_found_twice_is_deduplicated(aws, settings):
    inst = make_instance(aws, BUILD_ACCT, "us-east-1", APP)
    r = resolve_resources(aws, settings, "billing", Environment.BUILD, [inst["InstanceId"]])
    assert len(r.resources) == 1


def test_service_for_arn_handles_colon_style_resource_ids():
    from cloudops.tools.resolve import _service_for_arn
    assert _service_for_arn("arn:aws:rds:ap-south-1:111111111111:db:cloudops-drill-db") == "rds"
    assert _service_for_arn("arn:aws:lambda:ap-south-1:111111111111:function:cloudops-drill-orders") == "lambda"
    assert _service_for_arn("arn:aws:ec2:ap-south-1:111111111111:instance/i-1") == "ec2"
    assert _service_for_arn("arn:aws:rds:ap-south-1:111111111111:subgrp:x") is None


def test_terminated_instance_is_not_resolved_by_tags(aws, settings):
    gone = make_instance(aws, BUILD_ACCT, "us-east-1", APP)
    live = make_instance(aws, BUILD_ACCT, "us-east-1", APP)
    aws.read_client("ec2", BUILD_ACCT, "us-east-1").terminate_instances(InstanceIds=[gone["InstanceId"]])
    r = resolve_resources(aws, settings, "billing", Environment.BUILD, [])
    ids = [x.arn.rsplit("/", 1)[-1] for x in r.resources]
    assert live["InstanceId"] in ids and gone["InstanceId"] not in ids


def test_terminated_instance_is_not_resolved_by_name_or_id(aws, settings):
    gone = make_instance(aws, BUILD_ACCT, "us-east-1", {**APP, "Name": "old-web"})
    aws.read_client("ec2", BUILD_ACCT, "us-east-1").terminate_instances(InstanceIds=[gone["InstanceId"]])
    assert resolve_resources(aws, settings, None, Environment.BUILD, ["old-web"]).resources == []
    assert resolve_resources(aws, settings, None, Environment.BUILD, [gone["InstanceId"]]).resources == []


def test_deleted_ecs_service_is_not_resolved(aws, settings, monkeypatch):
    import cloudops.tools.resolve as rv
    arn = f"arn:aws:ecs:us-east-1:{BUILD_ACCT}:service/c1/web"
    monkeypatch.setattr(rv, "_by_tags", lambda f, a, reg, app, env: [
        rv.ResourceRef(account_id=a, region=reg, service="ecs", arn=arn, tags={})] if reg == "us-east-1" else [])
    # no such cluster/service exists in moto -> it must be dropped
    assert resolve_resources(aws, settings, "billing", Environment.BUILD, []).resources == []
