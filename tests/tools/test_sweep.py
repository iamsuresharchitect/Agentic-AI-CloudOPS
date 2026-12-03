from cloudops.models import ResourceRef
from cloudops.sweep import health_sweep
from tests.conftest import BUILD_ACCT
from tests.tools.conftest import make_instance

R = "us-east-1"


def ec2_ref(inst, tags=None):
    return ResourceRef(account_id=BUILD_ACCT, region=R, service="ec2",
                       arn=f"arn:aws:ec2:{R}:{BUILD_ACCT}:instance/{inst['InstanceId']}", tags=tags or {})


def by_check(findings):
    return {f.check: f for f in findings}


def test_stopped_instance_is_a_problem(aws, settings, fake_ssm):
    inst = make_instance(aws, BUILD_ACCT, R)
    aws.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[inst["InstanceId"]])
    f = health_sweep(aws, settings, [ec2_ref(inst)])
    assert f[0].result == "problem" and "stopped" in f[0].evidence


def test_stopped_service_from_services_tag_is_a_problem(aws, settings, fake_ssm):
    inst = make_instance(aws, BUILD_ACCT, R)
    fake_ssm.ping[inst["InstanceId"]] = "Online"
    fake_ssm.outputs = [{"Status": "Success", "StandardOutputContent": "stopped\nlog line", "StandardErrorContent": ""},
                        {"Status": "Success", "StandardOutputContent": "running", "StandardErrorContent": ""}]
    f = by_check(health_sweep(aws, settings, [ec2_ref(inst, {"Services": "nginx, httpd"})]))
    assert f["service nginx"].result == "problem" and "stopped" in f["service nginx"].evidence
    assert f["service httpd"].result == "ok"
    assert f["instance state"].result == "ok"


def test_ssm_offline_makes_service_check_inconclusive(aws, settings, fake_ssm):
    inst = make_instance(aws, BUILD_ACCT, R)
    f = by_check(health_sweep(aws, settings, [ec2_ref(inst, {"Services": "nginx"})]))
    assert f["service nginx"].result == "inconclusive" and "SSM" in f["service nginx"].evidence


def test_ecs_below_desired_is_a_problem(aws, settings, monkeypatch):
    import cloudops.sweep as sw
    monkeypatch.setattr(sw.services, "ecs_service_status",
                        lambda f, a, r, c, s: {"running": 0, "desired": 2, "stopped_tasks": [{"stopped_reason": "OOM"}]})
    ref = ResourceRef(account_id=BUILD_ACCT, region=R, service="ecs", arn=f"arn:aws:ecs:{R}:{BUILD_ACCT}:service/c1/web")
    f = health_sweep(aws, settings, [ref])
    assert f[0].result == "problem" and "running 0 of 2" in f[0].evidence


def test_lambda_throttles_are_a_problem(aws, settings, monkeypatch):
    import cloudops.sweep as sw
    monkeypatch.setattr(sw.services, "lambda_status", lambda f, a, r, n: {"errors_1h": 0, "throttles_1h": 7})
    ref = ResourceRef(account_id=BUILD_ACCT, region=R, service="lambda",
                      arn=f"arn:aws:lambda:{R}:{BUILD_ACCT}:function:orders")
    assert health_sweep(aws, settings, [ref])[0].result == "problem"


def test_tool_failure_is_inconclusive_not_a_crash(aws, settings, monkeypatch):
    import cloudops.sweep as sw
    def boom(*a, **k):
        raise RuntimeError("AccessDenied")
    monkeypatch.setattr(sw.services, "rds_status", boom)
    ref = ResourceRef(account_id=BUILD_ACCT, region=R, service="rds", arn=f"arn:aws:rds:{R}:{BUILD_ACCT}:db:db1")
    f = health_sweep(aws, settings, [ref])
    assert f[0].result == "inconclusive" and "AccessDenied" in f[0].evidence


def test_lambda_with_zero_reservation_is_a_problem_even_without_recent_traffic(aws, settings, monkeypatch):
    import cloudops.sweep as sw
    monkeypatch.setattr(sw.services, "lambda_status",
                        lambda f, a, r, n: {"errors_1h": 0, "throttles_1h": 0, "reserved_concurrency": 0})
    ref = ResourceRef(account_id=BUILD_ACCT, region=R, service="lambda",
                      arn=f"arn:aws:lambda:{R}:{BUILD_ACCT}:function:orders")
    findings = {f.check: f for f in health_sweep(aws, settings, [ref])}
    assert findings["lambda concurrency"].result == "problem"
    assert "reserved concurrency is 0" in findings["lambda concurrency"].evidence


def test_lambda_with_no_reservation_has_no_concurrency_problem(aws, settings, monkeypatch):
    import cloudops.sweep as sw
    monkeypatch.setattr(sw.services, "lambda_status",
                        lambda f, a, r, n: {"errors_1h": 0, "throttles_1h": 0, "reserved_concurrency": None})
    ref = ResourceRef(account_id=BUILD_ACCT, region=R, service="lambda",
                      arn=f"arn:aws:lambda:{R}:{BUILD_ACCT}:function:orders")
    assert all(f.result == "ok" for f in health_sweep(aws, settings, [ref]))
