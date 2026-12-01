from datetime import datetime, timedelta, timezone

from cloudops.tools.observe import (cloudwatch_alarms, cloudwatch_metrics, health_events, logs_query,
                                    recent_changes)
from tests.conftest import BUILD_ACCT
from tests.tools.conftest import stub_service

R = "us-east-1"


def test_metrics_summary_matches_datapoints(aws):
    cw = aws.read_client("cloudwatch", BUILD_ACCT, R)
    now = datetime.now(timezone.utc)
    for i, v in enumerate([10.0, 95.0, 50.0]):
        cw.put_metric_data(Namespace="AWS/EC2", MetricData=[{
            "MetricName": "CPUUtilization", "Dimensions": [{"Name": "InstanceId", "Value": "i-1"}],
            "Timestamp": now - timedelta(minutes=30 - i * 10), "Value": v}])
    out = cloudwatch_metrics(aws, BUILD_ACCT, R, "AWS/EC2", "CPUUtilization", {"InstanceId": "i-1"}, stat="Maximum")
    assert out["datapoints"] and out["max"] == max(p["value"] for p in out["datapoints"]) == 95.0
    assert out["datapoints"] == sorted(out["datapoints"], key=lambda p: p["timestamp"])


def test_metrics_with_no_data(aws):
    out = cloudwatch_metrics(aws, BUILD_ACCT, R, "AWS/EC2", "CPUUtilization", {"InstanceId": "i-none"})
    assert out["datapoints"] == [] and out["latest"] is None


def test_alarms_filtered_to_resource(aws):
    cw = aws.read_client("cloudwatch", BUILD_ACCT, R)
    for name, iid in (("cpu-i1", "i-1"), ("cpu-i2", "i-2")):
        cw.put_metric_alarm(AlarmName=name, MetricName="CPUUtilization", Namespace="AWS/EC2", Statistic="Average",
                            Period=300, EvaluationPeriods=1, Threshold=80, ComparisonOperator="GreaterThanThreshold",
                            Dimensions=[{"Name": "InstanceId", "Value": iid}])
    assert [a["name"] for a in cloudwatch_alarms(aws, BUILD_ACCT, R, "i-1")["alarms"]] == ["cpu-i1"]


def test_logs_query_returns_rows(aws, monkeypatch):
    st = stub_service(monkeypatch, aws, "logs")
    st.add_response("start_query", {"queryId": "q1"})
    st.add_response("get_query_results", {"status": "Complete", "results": [
        [{"field": "@message", "value": "ERROR out of memory"}]]})
    out = logs_query(aws, BUILD_ACCT, R, "/app/web", "fields @message | limit 5")
    assert out["rows"] == [{"@message": "ERROR out of memory"}]


def test_health_without_subscription_returns_empty(aws, monkeypatch):
    st = stub_service(monkeypatch, aws, "health")
    st.add_client_error("describe_events", service_error_code="SubscriptionRequiredException")
    assert health_events(aws, BUILD_ACCT, R) == {
        "events": [], "note": "AWS Health API not available on this support plan"}


def test_recent_changes_lists_write_events(aws, monkeypatch):
    st = stub_service(monkeypatch, aws, "cloudtrail")
    st.add_response("lookup_events", {"Events": [
        {"EventName": "ModifyInstanceAttribute", "EventTime": datetime.now(timezone.utc), "Username": "bob",
         "ReadOnly": "false", "Resources": [{"ResourceName": "i-1"}]},
        {"EventName": "DescribeInstances", "EventTime": datetime.now(timezone.utc), "Username": "bob",
         "ReadOnly": "true", "Resources": [{"ResourceName": "i-1"}]}]})
    out = recent_changes(aws, BUILD_ACCT, R, "i-1")
    assert [e["event"] for e in out["cloudtrail"]] == ["ModifyInstanceAttribute"]
