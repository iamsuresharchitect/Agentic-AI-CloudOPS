import os

import pytest

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("AWS_SECURITY_TOKEN", "testing")
os.environ.setdefault("AWS_SESSION_TOKEN", "testing")

BUILD_ACCT = "111111111111"
DEVQA_ACCT = "222222222222"
PROD_ACCT = "333333333333"


@pytest.fixture
def settings_dict():
    return {
        "accounts": {"Build": BUILD_ACCT, "Dev": DEVQA_ACCT, "QA": DEVQA_ACCT, "Prod": PROD_ACCT},
        "regions": ["us-east-1", "ap-southeast-1"],
        "snow_instance_url": "https://dev00000.service-now.com",
        "snow_secret_arn": "arn:aws:secretsmanager:us-east-1:111111111111:secret:cloudops/servicenow",
        "hmac_secret_arn": "arn:aws:secretsmanager:us-east-1:111111111111:secret:cloudops/hmac",
        "allowed_services": ["nginx", "W3SVC", "httpd", "Spooler"],
        "allowed_instance_types": ["t3.small", "t3.medium", "t3.large", "t3.xlarge"],
        "cleanup_path_sets": {"linux_logs": ["/var/log/app", "/tmp"], "windows_temp": ["C:\Windows\Temp"]},
        "state_table": "cloudops-incidents",
        "transcript_bucket": "cloudops-transcripts",
        "require_managed_tag": False,  # tests opt in explicitly where they test the tag check
    }


@pytest.fixture
def settings(settings_dict):
    from cloudops.config import Settings

    return Settings.model_validate(settings_dict)
