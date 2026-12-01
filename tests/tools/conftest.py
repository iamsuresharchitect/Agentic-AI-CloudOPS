import boto3
import pytest
from moto import mock_aws

from cloudops.aws.sessions import SessionFactory


@pytest.fixture
def aws(settings):
    """moto-backed factory; create fixtures with factory.read_client (moto permits writes)."""
    with mock_aws():
        yield SessionFactory(settings, boto3.Session(region_name="us-east-1"))


def make_instance(f, account, region, tags=None, platform=None):
    ec2 = f.read_client("ec2", account, region)
    images = ec2.describe_images(Owners=["amazon"])["Images"]
    ami = next(i["ImageId"] for i in images if (i.get("Platform") or "").lower() != "windows")
    kw = dict(ImageId=ami, MinCount=1, MaxCount=1, InstanceType="t3.small")
    if tags:
        kw["TagSpecifications"] = [{"ResourceType": "instance",
                                   "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}]
    inst = ec2.run_instances(**kw)["Instances"][0]
    return inst


def stub_service(monkeypatch, factory, service, region="us-east-1"):
    """Replace read_client(service) with a botocore-stubbed client; returns the Stubber (activated)."""
    import boto3
    from botocore.stub import Stubber

    client = boto3.client(service, region_name=region)
    stubber = Stubber(client)
    real = factory.read_client

    def fake(svc, account, reg):
        return client if svc == service else real(svc, account, reg)

    monkeypatch.setattr(factory, "read_client", fake)
    stubber.activate()
    return stubber


class FakeSSM:
    """Minimal SSM client for APIs moto does not implement (describe_instance_information, send_command)."""

    def __init__(self):
        self.ping: dict[str, str] = {}
        self.platform: dict[str, str] = {}
        self.commands: list[dict] = []
        self.outputs: list[dict] = []

    def describe_instance_information(self, Filters):
        ids = Filters[0]["Values"]
        return {"InstanceInformationList": [
            {"InstanceId": i, "PingStatus": self.ping[i], "PlatformType": self.platform.get(i, "Linux")}
            for i in ids if i in self.ping]}

    def send_command(self, **kw):
        self.commands.append(kw)
        return {"Command": {"CommandId": f"cmd-{len(self.commands)}"}}

    def get_command_invocation(self, CommandId, InstanceId, PluginName=None):
        """Behaves like real SSM for our two-step (linux/windows) documents: output is only returned per step."""
        cmd = self.commands[int(CommandId.split("-")[1]) - 1]
        platform = self.platform.get(InstanceId, "Linux").lower()
        if PluginName is None:
            if not hasattr(self, "_pending"):
                self._pending = {}
            if CommandId not in self._pending:
                self._pending[CommandId] = self.outputs.pop(0) if self.outputs else {
                    "Status": "Success", "StandardOutputContent": "", "StandardErrorContent": ""}
            return {**self._pending[CommandId], "StandardOutputContent": None, "StandardErrorContent": None}
        if PluginName != platform:
            return {"Status": "Success", "StandardOutputContent":
                    f"Step execution skipped due to unsatisfied preconditions. Step name: {PluginName}",
                    "StandardErrorContent": ""}
        return self._pending.get(CommandId) or {"Status": "Success", "StandardOutputContent": "",
                                               "StandardErrorContent": ""}


@pytest.fixture
def fake_ssm(aws, monkeypatch):
    ssm = FakeSSM()
    real = aws.read_client

    def fake(svc, account, region):
        return ssm if svc == "ssm" else real(svc, account, region)

    monkeypatch.setattr(aws, "read_client", fake)
    return ssm
