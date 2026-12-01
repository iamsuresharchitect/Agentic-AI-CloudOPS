"""CDK entry point. Usage: cdk deploy -c servicenow_egress_cidrs=x.x.x.x/32 -c settings=config/settings.json"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aws_cdk as cdk  # noqa: E402

from infra.agent_stack import AgentStack  # noqa: E402

app = cdk.App()
settings_path = app.node.try_get_context("settings") or "config/settings.json"
settings = json.loads(Path(settings_path).read_text(encoding="utf-8"))
AgentStack(app, "CloudOpsAgent", settings=settings, code_path=app.node.try_get_context("code_path") or "build/lambda",
           env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region=os.environ.get("CDK_DEFAULT_REGION")))
app.synth()
