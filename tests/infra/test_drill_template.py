from tests.cfn import load

TAGGABLE = {"AWS::EC2::Instance", "AWS::RDS::DBInstance", "AWS::ECS::Service", "AWS::Lambda::Function"}


def test_drill_resources_tagged_for_build_and_app():
    res = load("infra/target/fault-drill-instances.yaml")["Resources"]
    found = {r["Type"] for r in res.values()}
    assert TAGGABLE <= found
    for name, r in res.items():
        if r["Type"] in TAGGABLE:
            tags = {t["Key"]: t["Value"] for t in r["Properties"]["Tags"]}
            assert tags.get("Application") == "cloudops-drill" and tags.get("Environment") == "Build", name


def test_drill_instances_are_ssm_managed_linux_and_windows():
    res = load("infra/target/fault-drill-instances.yaml")["Resources"]
    instances = [r for r in res.values() if r["Type"] == "AWS::EC2::Instance"]
    assert len(instances) == 2 and all("IamInstanceProfile" in i["Properties"] for i in instances)
    services = sorted(next(t["Value"] for t in i["Properties"]["Tags"] if t["Key"] == "Services") for i in instances)
    assert services == ["W3SVC", "nginx"]
