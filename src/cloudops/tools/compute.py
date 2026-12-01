"""Read-only EC2, ELB and network tools."""
from __future__ import annotations

from cloudops.aws.sessions import SessionFactory

CONSOLE_LIMIT = 4000


def _describe_instance(ec2, instance_id: str) -> dict:
    return ec2.describe_instances(InstanceIds=[instance_id])["Reservations"][0]["Instances"][0]


def _ssm_ping(f: SessionFactory, account_id: str, region: str, instance_id: str) -> str:
    ssm = f.read_client("ssm", account_id, region)
    info = ssm.describe_instance_information(
        Filters=[{"Key": "InstanceIds", "Values": [instance_id]}])["InstanceInformationList"]
    return info[0]["PingStatus"] if info else "NotManaged"


def ec2_describe(f: SessionFactory, account_id: str, region: str, instance_id: str) -> dict:
    ec2 = f.read_client("ec2", account_id, region)
    inst = _describe_instance(ec2, instance_id)
    statuses = ec2.describe_instance_status(InstanceIds=[instance_id], IncludeAllInstances=True)["InstanceStatuses"]
    st = statuses[0] if statuses else {}
    vols = ec2.describe_volumes(Filters=[{"Name": "attachment.instance-id", "Values": [instance_id]}])["Volumes"]
    return {
        "instance_id": instance_id,
        "state": inst["State"]["Name"],
        "state_reason": (inst.get("StateReason") or {}).get("Message") or inst.get("StateTransitionReason") or "",
        "instance_type": inst["InstanceType"],
        "platform": "windows" if (inst.get("Platform") or "").lower() == "windows" else "linux",
        "launch_time": str(inst.get("LaunchTime")),
        "system_status": st.get("SystemStatus", {}).get("Status", "not-applicable"),
        "instance_status": st.get("InstanceStatus", {}).get("Status", "not-applicable"),
        "scheduled_events": [e.get("Description") for e in st.get("Events", [])],
        "ssm_ping_status": _ssm_ping(f, account_id, region, instance_id),
        "volumes": [{"volume_id": v["VolumeId"], "size_gb": v["Size"], "state": v["State"]} for v in vols],
        "security_group_ids": [g["GroupId"] for g in inst.get("SecurityGroups", [])],
        "iam_instance_profile": (inst.get("IamInstanceProfile") or {}).get("Arn"),
        "private_ip": inst.get("PrivateIpAddress"),
        "tags": {t["Key"]: t["Value"] for t in inst.get("Tags", [])},
    }


def ec2_console_output(f: SessionFactory, account_id: str, region: str, instance_id: str) -> dict:
    ec2 = f.read_client("ec2", account_id, region)
    out = ec2.get_console_output(InstanceId=instance_id, Latest=True).get("Output") or ""
    return {"instance_id": instance_id, "output": out[-CONSOLE_LIMIT:]}


def _rules(perms: list[dict]) -> list[dict]:
    rules = []
    for p in perms:
        rules.append({
            "protocol": p.get("IpProtocol"), "from_port": p.get("FromPort"), "to_port": p.get("ToPort"),
            "cidrs": [r["CidrIp"] for r in p.get("IpRanges", [])] + [r["CidrIpv6"] for r in p.get("Ipv6Ranges", [])],
            "source_groups": [g["GroupId"] for g in p.get("UserIdGroupPairs", [])],
        })
    return rules


def security_group_rules(f: SessionFactory, account_id: str, region: str, group_ids: list[str]) -> dict:
    ec2 = f.read_client("ec2", account_id, region)
    groups = ec2.describe_security_groups(GroupIds=group_ids)["SecurityGroups"]
    return {"groups": [{"group_id": g["GroupId"], "name": g["GroupName"], "inbound": _rules(g["IpPermissions"]),
                        "outbound": _rules(g.get("IpPermissionsEgress", []))} for g in groups]}


def elb_target_health(f: SessionFactory, account_id: str, region: str, target_group_arn: str) -> dict:
    elb = f.read_client("elbv2", account_id, region)
    desc = elb.describe_target_health(TargetGroupArn=target_group_arn)["TargetHealthDescriptions"]
    return {"target_group_arn": target_group_arn, "targets": [{
        "id": d["Target"]["Id"], "port": d["Target"].get("Port"),
        "state": d["TargetHealth"].get("State"), "reason": d["TargetHealth"].get("Reason"),
        "description": d["TargetHealth"].get("Description")} for d in desc]}
