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
    ami = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    kw = dict(ImageId=ami, MinCount=1, MaxCount=1, InstanceType="t3.small")
    if tags:
        kw["TagSpecifications"] = [{"ResourceType": "instance",
                                   "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}]
    inst = ec2.run_instances(**kw)["Instances"][0]
    return inst
