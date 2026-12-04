"""Find the AWS resources a ticket is about: tags first, then identifiers in the text."""
from __future__ import annotations

import ipaddress
import re

from botocore.exceptions import ClientError
from pydantic import BaseModel, Field

from cloudops.aws.sessions import SessionFactory
from cloudops.config import Settings, account_for
from cloudops.models import Environment, ResourceRef

_INSTANCE_ID = re.compile(r"^i-[0-9a-f]{8,17}$")


class ResolveResult(BaseModel):
    resources: list[ResourceRef] = Field(default_factory=list)
    untagged: list[str] = Field(default_factory=list)
    searched: list[str] = Field(default_factory=list)


def _service_for_arn(arn: str) -> str | None:
    parts = arn.split(":", 5)  # the resource part may itself contain ':' (rds db:..., lambda function:...)
    if len(parts) < 6:
        return None
    svc, res = parts[2], parts[5]
    if svc == "ec2" and res.startswith("instance/"):
        return "ec2"
    if svc == "ecs" and res.startswith("service/"):
        return "ecs"
    if svc == "rds" and res.startswith("db:"):
        return "rds"
    if svc == "lambda" and res.startswith("function:"):
        return "lambda"
    if svc == "elasticloadbalancing" and res.startswith(("loadbalancer/", "targetgroup/")):
        return "elb"
    return None


def _tags(tag_list: list[dict] | None) -> dict[str, str]:
    return {t["Key"]: t["Value"] for t in tag_list or []}


def _instance_ref(account: str, region: str, inst: dict) -> ResourceRef:
    tags = _tags(inst.get("Tags"))
    return ResourceRef(
        account_id=account, region=region, service="ec2",
        arn=f"arn:aws:ec2:{region}:{account}:instance/{inst['InstanceId']}",
        name=tags.get("Name"), tags=tags,
    )


def _accounts(settings: Settings, environment: Environment | None) -> list[str]:
    if environment is not None:
        return [account_for(settings, environment)]
    prod = settings.accounts.get(Environment.PROD)
    ordered = [settings.accounts[e] for e in (Environment.BUILD, Environment.DEV, Environment.QA) if e in settings.accounts]
    return [a for a in dict.fromkeys(ordered) if a != prod]


def _by_tags(f, account, region, application, environment) -> list[ResourceRef]:
    client = f.read_client("resourcegroupstaggingapi", account, region)
    refs = []
    for page in client.get_paginator("get_resources").paginate(
        TagFilters=[{"Key": "Application", "Values": [application]},
                    {"Key": "Environment", "Values": [environment.value]}]
    ):
        for m in page["ResourceTagMappingList"]:
            svc = _service_for_arn(m["ResourceARN"])
            if svc:
                tags = _tags(m.get("Tags"))
                refs.append(ResourceRef(account_id=account, region=region, service=svc,
                                        arn=m["ResourceARN"], name=tags.get("Name"), tags=tags))
    return refs


_LIVE_STATES = {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]}
_GONE = {"InvalidInstanceID.NotFound", "DBInstanceNotFound", "ResourceNotFoundException", "ClusterNotFoundException",
         "ServiceNotFoundException"}


def _ec2_filters(identifier: str) -> list[list[dict]]:
    if _INSTANCE_ID.match(identifier):
        found = [[{"Name": "instance-id", "Values": [identifier]}]]
    else:
        try:
            ipaddress.ip_address(identifier)
            found = [[{"Name": "private-ip-address", "Values": [identifier]}],
                     [{"Name": "ip-address", "Values": [identifier]}]]
        except ValueError:
            found = [[{"Name": "tag:Name", "Values": [identifier]}],
                     [{"Name": "private-dns-name", "Values": [identifier]}],
                     [{"Name": "dns-name", "Values": [identifier]}]]
    return [flt + [_LIVE_STATES] for flt in found]  # terminated instances stay visible in AWS for a while


def _still_exists(f, ref: ResourceRef) -> bool:
    """The tag index lags behind deletions; drop resources that are gone. Unknown errors keep the resource."""
    try:
        c = f.read_client({"elb": "elbv2"}.get(ref.service, ref.service), ref.account_id, ref.region)
        if ref.service == "ec2":
            inst = c.describe_instances(InstanceIds=[ref.arn.rsplit("/", 1)[-1]])["Reservations"]
            states = [i["State"]["Name"] for r in inst for i in r["Instances"]]
            return bool(states) and states[0] not in ("terminated", "shutting-down")
        if ref.service == "ecs":
            parts = ref.arn.split(":", 5)[5].split("/")
            cluster, name = (parts[1], parts[2]) if len(parts) == 3 else ("default", parts[1])
            svcs = c.describe_services(cluster=cluster, services=[name]).get("services", [])
            return bool(svcs) and svcs[0].get("status") == "ACTIVE"
        if ref.service == "rds":
            return bool(c.describe_db_instances(DBInstanceIdentifier=ref.arn.rsplit(":", 1)[-1])["DBInstances"])
        if ref.service == "lambda":
            c.get_function_configuration(FunctionName=ref.arn.split(":function:", 1)[1].split(":")[0])
            return True
    except ClientError as e:
        return e.response["Error"]["Code"] not in _GONE
    except Exception:
        return True
    return True


def _by_identifier(f, account, region, identifier) -> list[ResourceRef]:
    refs: list[ResourceRef] = []
    ec2 = f.read_client("ec2", account, region)
    for filters in _ec2_filters(identifier):
        for res in ec2.describe_instances(Filters=filters)["Reservations"]:
            refs.extend(_instance_ref(account, region, i) for i in res["Instances"])
    if _INSTANCE_ID.match(identifier):
        return refs
    try:
        for db in f.read_client("rds", account, region).describe_db_instances(DBInstanceIdentifier=identifier)["DBInstances"]:
            tags = _tags(db.get("TagList"))
            refs.append(ResourceRef(account_id=account, region=region, service="rds",
                                    arn=db["DBInstanceArn"], name=db["DBInstanceIdentifier"], tags=tags))
    except ClientError:
        pass
    try:
        fn = f.read_client("lambda", account, region).get_function(FunctionName=identifier)
        arn = fn["Configuration"]["FunctionArn"]
        refs.append(ResourceRef(account_id=account, region=region, service="lambda", arn=arn,
                                name=fn["Configuration"]["FunctionName"], tags=fn.get("Tags", {})))
    except ClientError:
        pass
    return refs


def resolve_resources(
    f: SessionFactory, s: Settings, application: str | None, environment: Environment | None,
    identifiers: list[str],
) -> ResolveResult:
    found: dict[str, ResourceRef] = {}
    untagged: list[str] = []
    searched: list[str] = []
    for account in _accounts(s, environment):
        for region in s.regions:
            searched.append(f"{account}/{region}")
            if application and environment:
                for ref in _by_tags(f, account, region, application, environment):
                    found.setdefault(ref.arn, ref)
            for ident in identifiers:
                for ref in _by_identifier(f, account, region, ident.strip()):
                    if ref.arn not in found:
                        found[ref.arn] = ref
                        if "Application" not in ref.tags:
                            untagged.append(ref.arn)
    live = [r for r in found.values() if _still_exists(f, r)]
    live_arns = {r.arn for r in live}
    return ResolveResult(resources=live, untagged=[a for a in untagged if a in live_arns], searched=searched)
