# CloudOps Agent: setup guide (sandbox)

This guide sets up the whole CloudOps agent in one AWS sandbox account and one ServiceNow instance, then proves it with fault drills. Follow the steps in order. Every command is for **Windows PowerShell**, run from the repository root unless a step says otherwise.

- How it works: [`docs/architecture/cloudops-architecture.html`](architecture/cloudops-architecture.html)
- Expected time: about 3 hours (most of it in ServiceNow, step 9).
- Running cost in a sandbox: agent about $0.25/day idle (mostly the WAF), plus a few cents per investigation. Drill resources add about $3–4/day while they run (step 12).

> **Use a sandbox account.** The agent only acts after an approval, but these steps create IAM roles that can restart servers and change Lambda settings in the target account.

---

## 0. Fill in your values

You will reuse these values throughout. Write them down before you start.

| Placeholder | Meaning | Example |
|---|---|---|
| `<ACCOUNT_ID>` | AWS sandbox account id (hosts the agent and is also the target) | `123456789012` |
| `<REGION>` | AWS region for the agent, the drills and Bedrock | `ap-south-1` |
| `<PROFILE>` | AWS CLI profile name you create in step 3 | `cloudops-admin` |
| `<SNOW>` | ServiceNow instance URL, no trailing slash | `https://dev12345.service-now.com` |
| `<SNOW_IP>` | ServiceNow outbound IP, found in step 6 | `148.139.124.20` |
| `<MODEL_ID>` | Bedrock model / inference profile, chosen in step 4 | `apac.amazon.nova-pro-v1:0` |

---

## 1. Install the tools

```powershell
winget install --id Git.Git -e
winget install --id Python.Python.3.12 -e
winget install --id Amazon.AWSCLI -e
winget install --id Hashicorp.Terraform -e
```

Close and reopen PowerShell, then check:

```powershell
git --version; python --version; aws --version; terraform version
```

You need Python 3.12 or later and Terraform 1.6 or later.

## 2. Get the code

From GitHub:

```powershell
git clone https://github.com/iamsuresharchitect/Agentic-AI-CloudOPS.git
cd Agentic-AI-CloudOPS
git checkout feat/poc-phase1
```

Or from the release zip: extract it, then `cd` into the extracted folder. The zip already contains `build\lambda`, so you can skip the build in step 7 if `pip` cannot reach the internet.

Create the Python environment and run the tests (about 5 minutes; all should pass):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
python -m pip install --upgrade pip
pip install -e ".[dev]"
python -m pytest -q
```

## 3. AWS access

The setup needs an admin identity in the sandbox account. For example, an IAM user with `AdministratorAccess` and an access key for CLI use only. Store the key in a named profile:

```powershell
aws configure --profile <PROFILE>
#   AWS Access Key ID:      (paste)
#   AWS Secret Access Key:  (paste)
#   Default region name:    <REGION>
#   Default output format:  json
aws sts get-caller-identity --profile <PROFILE>
```

The last command must print `<ACCOUNT_ID>`. Set the profile for this PowerShell window:

```powershell
$env:AWS_PROFILE = "<PROFILE>"
```

## 4. Choose the Bedrock model

List the Nova models and inference profiles your account can use in `<REGION>`:

```powershell
aws bedrock list-inference-profiles --region <REGION> --query "inferenceProfileSummaries[?contains(inferenceProfileId,'nova')].[inferenceProfileId,status]" --output table
```

Pick one:

- **`apac.amazon.nova-pro-v1:0`** (recommended, as used in the drills): data stays in Asia-Pacific. In the US use `us.amazon.nova-pro-v1:0`; in the EU use `eu.amazon.nova-pro-v1:0`.
- `global.amazon.nova-2-lite-v1:0`: cheaper, but it processes requests in any region and was less reliable in the drills.

## 5. Write the agent configuration

```powershell
Copy-Item config\settings.example.json config\settings.json
notepad config\settings.json
```

Edit these fields. The four fields that say `set-by-deploy` stay as they are; Terraform fills them in.

| Field | Set to |
|---|---|
| `accounts` | `{"Build": "<ACCOUNT_ID>"}` |
| `regions` | `["<REGION>"]` (add more later; each needs step 9 of section 8) |
| `bedrock_region` | `<REGION>` |
| `model_id` | `<MODEL_ID>` |
| `snow_instance_url` | `<SNOW>` |
| `allowed_instance_types` | Sizes your account allows. Free Tier accounts only allow `t3.micro`, `t3.small`, `c7i-flex.large` (check: `aws ec2 describe-instance-types --filters Name=free-tier-eligible,Values=true --query "InstanceTypes[].InstanceType" --region <REGION>`) |

Check the model works (one tiny call, a fraction of a cent):

```powershell
$env:CLOUDOPS_CONFIG = "config\settings.json"
python -m cloudops.agent.brain --smoke
```

Expected: `model=<MODEL_ID> region=<REGION> toolUse=yes`.

## 6. Find your ServiceNow instance's outbound IP

The API firewall only lets your instance in. In ServiceNow, open **All → System Definition → Scripts - Background**, paste this, and click **Run script**:

```javascript
var r = new sn_ws.RESTMessageV2();
r.setHttpMethod('get');
r.setEndpoint('https://checkip.amazonaws.com');
gs.info('CloudOps egress IP: ' + r.execute().getBody());
```

Note the IP as `<SNOW_IP>`. Run it 3–4 times: if the IP changes, list every IP you see in step 8.

## 7. Build the Lambda package

```powershell
.\scripts\build_lambda.ps1
```

Expected: `built build\lambda (about 12 MB)`. It downloads Linux builds of the dependencies, so it works from Windows.

## 8. Deploy the AWS side (Terraform)

Deploy the agent stack **first**. The target roles trust the agent's roles, so those roles must already exist.

### 8a. Agent stack

```powershell
cd terraform\agent
Copy-Item terraform.tfvars.example terraform.tfvars
notepad terraform.tfvars      # region = "<REGION>", servicenow_egress_cidrs = ["<SNOW_IP>/32"]
terraform init
terraform plan -out tfplan    # expect about 47 to add, 0 to change, 0 to destroy
terraform apply tfplan
terraform output
cd ..\..
```

Keep the outputs: `intake_url`, `approval_url`, `hmac_secret_name`, `servicenow_secret_name`.

### 8b. Target roles and SSM documents

```powershell
cd terraform\target
Copy-Item terraform.tfvars.example terraform.tfvars
notepad terraform.tfvars      # region = "<REGION>", agent_account_id = "<ACCOUNT_ID>", create_roles = true
terraform init
terraform workspace select -or-create <REGION>
terraform plan -out tfplan    # expect 13 to add
terraform apply tfplan
cd ..\..
```

For **each additional region** the agent should investigate, add an SSM-documents-only run:

```powershell
cd terraform\target
terraform workspace select -or-create <OTHER_REGION>
terraform apply -var region=<OTHER_REGION> -var create_roles=false
cd ..\..
```

### 8c. Quick checks

```powershell
# The firewall blocks everyone except ServiceNow: expect 403
curl.exe -s -o NUL -w "%{http_code}`n" -X POST "<intake_url>"
# Kill switch exists and is off
aws ssm get-parameter --name /cloudops/execution_enabled --query Parameter.Value --output text --region <REGION>
```

## 9. Set up ServiceNow

These steps were tested on the **Australia** release. On other releases, menu names can differ slightly. Log in as an admin.

### 9.1 Approver group

**All → Groups → New**
- Name: `TechOPS Server Engineer Team` (exactly this)
- Description: `Approves and owns CloudOps agent fixes`

**Submit**. Then open the group, go to the **Group Members** tab, click **Edit…**, add yourself and the engineers who will approve, and click **Save**.

### 9.2 Integration role

**All → Roles → New**, Name `u_cloudops_integration`, **Submit**.

### 9.3 Agent user

**All → Users → New**
- User ID: `cloudops.agent`, First name `CloudOps`, Last name `Agent`
- Tick **Internal Integration User** (on older releases: **Web service access only**). Leave the password empty.

**Submit**. Reopen the user, go to the **Roles** tab, click **Edit…**, add `itil` and `u_cloudops_integration`, and click **Save**.

### 9.4 Allow client-credential logins

Open `<SNOW>/sys_properties_list.do?sysparm_query=name=glide.oauth.inbound.client.credential.grant_type.enabled`

- **If a row exists:** set Value `true`, then **Update**.
- **If "No records":** click **New** and set Name `glide.oauth.inbound.client.credential.grant_type.enabled`, Type `true | false`, Value `true`. **Submit**.

### 9.5 OAuth client for the agent

Open `<SNOW>/oauth_entity_list.do`, click **New**, then **New Inbound Integration Experience**, then **New integration**, then **OAuth – Client credentials grant**.

- Name: `CloudOps Agent`
- Provider name: `AWS`
- OAuth application user: `cloudops.agent`

**Save**. At the "Assign auth scope" prompt, choose **Skip for now**. Then reopen the record and **assign the auth scope `useraccount`**. Without a scope, every API call returns 403.

Keep the page with the **Client ID** and **Client secret** open for the next step.

### 9.6 Store the OAuth client in AWS

In PowerShell (paste each value when asked; the secret is hidden):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\store_snow_secret.ps1 -Profile <PROFILE> -Region <REGION>
```

Expected: a table with `cloudops/servicenow` and **Stored.**

Check that the agent can log in to ServiceNow and read what it needs:

```powershell
python scripts\snow_check_agent.py <SNOW> <REGION>
```

Expected: `OAuth token: OK`, then four `OK` lines. **TechOPS group** shows `NO ROWS` until step 9.1 is done.

### 9.7 Incident fields

**Application** (text): open `<SNOW>/sys_dictionary.do?sys_id=-1&sysparm_query=name=incident` and set Type `String`, Column label `Application`, Column name `u_application`, Max length `100`. **Submit**.

**Environment** (choice): open the same link and set Type `Choice`, Column label `Environment`, Column name `u_environment`. **Submit**. Then open each link below and click **Submit** to add its choice:

- `<SNOW>/sys_choice.do?sys_id=-1&sysparm_query=name=incident^element=u_environment^language=en^label=Build^value=Build^sequence=10`
- `<SNOW>/sys_choice.do?sys_id=-1&sysparm_query=name=incident^element=u_environment^language=en^label=Dev^value=Dev^sequence=20`
- `<SNOW>/sys_choice.do?sys_id=-1&sysparm_query=name=incident^element=u_environment^language=en^label=QA^value=QA^sequence=30`
- `<SNOW>/sys_choice.do?sys_id=-1&sysparm_query=name=incident^element=u_environment^language=en^label=Prod^value=Prod^sequence=40`

**Infrastructure category.** Open this link and click **Submit**:
`<SNOW>/sys_choice.do?sys_id=-1&sysparm_query=name=incident^element=category^language=en^label=Infrastructure^value=Infrastructure^sequence=60`

**Show the fields on the form.** Open a new incident, then **≡ → Configure → Form Layout**. Click **Not Now** on the Form Builder prompt. Move **Application** and **Environment** into **Selected**, and click **Save**.

### 9.8 Proposed-fix table

Open `<SNOW>/sys_db_object.do?sys_id=-1`.

- Label: `CloudOps Proposed Fix`
- Name: `u_cloudops_proposed_fix`
- Leave "Extends table" empty.

In **Columns**, add these **string** columns: `Proposal ID` (64), `Actions` (4000), `Action hash` (64), `Risk` (16), `Impact` (4000), `Rollback` (4000), `Status` (16). Add one **Date/Time** column, `Decided at`. **Submit**.

Add the two **reference** columns with these links. On each, check that the Reference field (on the **Reference Specification** tab) is set, type the Column label, and click **Submit**:

- `<SNOW>/sys_dictionary.do?sys_id=-1&sysparm_query=name=u_cloudops_proposed_fix^internal_type=reference^column_label=Incident^element=u_incident^reference=incident`
- `<SNOW>/sys_dictionary.do?sys_id=-1&sysparm_query=name=u_cloudops_proposed_fix^internal_type=reference^column_label=Approver^element=u_approver^reference=sys_user`

Check that `<SNOW>/sys_dictionary_list.do?sysparm_query=name=u_cloudops_proposed_fix` lists all 10 `u_` columns.

**Table access.** ServiceNow created the role `u_cloudops_proposed_fix_user` with the table. Add that role to the user `cloudops.agent` (Roles tab) **and** to the group `TechOPS Server Engineer Team` (Roles tab).

### 9.9 System properties

Open each link and click **Submit**. Use the URLs from `terraform output` in step 8a.

- `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.intake_url^type=string^value=<intake_url>`
- `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.approval_url^type=string^value=<approval_url>`
- `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.techops_group^type=string^value=TechOPS%20Server%20Engineer%20Team`
- `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.trigger_category^type=string^value=Infrastructure`

**Signing secret.** First copy it to the clipboard without displaying it:

```powershell
aws secretsmanager get-secret-value --secret-id cloudops/hmac --region <REGION> --query SecretString --output text | Set-Clipboard
```

Then open `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.hmac_secret^type=string`, paste into **Value**, set **Read roles** to `admin`, and click **Submit**.

### 9.10 Scripts

Copy each file's full content from the repository (**Ctrl+A**, **Ctrl+C**) into the Script field, replacing the template text.

1. **Script Include**: open `<SNOW>/sys_script_include.do?sys_id=-1&sysparm_query=name=CloudOpsAgentApi` and paste `servicenow\script_include\CloudOpsAgentApi.js`. **Submit**.
2. **Business Rule**: open `<SNOW>/sys_script.do?sys_id=-1&sysparm_query=name=CloudOps%20incident%20outbound^collection=incident^when=after^action_insert=true^action_update=true^advanced=true^order=1000`. On the **Advanced** tab, paste `servicenow\business_rule\cloudops_incident_outbound.js`. **Submit**.
3. **Approve button**: open `<SNOW>/sys_ui_action.do?sys_id=-1&sysparm_query=name=Approve%20fix^table=incident^action_name=cloudops_approve_fix^form_button=true^show_update=true^active=true` and set Condition to:
   ```
   new CloudOpsAgentApi().isTechOps() && new CloudOpsAgentApi().hasPendingFix(current.getUniqueValue())
   ```
   Paste `servicenow\ui_action\approve_fix.js` into Script. **Submit**.
4. **Reject button**: same as step 3, using `name=Reject%20fix^…^action_name=cloudops_reject_fix` and `servicenow\ui_action\reject_fix.js`.

## 10. First end-to-end test (read-only)

The kill switch is **off**, so the agent investigates and proposes, but nothing can change in AWS.

Create an incident with:
- Category: `Infrastructure`
- Application: any value, e.g. `test-app`
- Environment: `Build`
- Short description: `website is down`
- Assigned to: leave empty

Within about a minute you should see:
- **Assigned to = CloudOps Agent**
- A "Picked up" work note
- An "Investigation findings" note with a **Health sweep** section

With no tagged resources, the agent asks the caller one question. Assign the ticket to yourself, and the agent posts "stepping back".

Watch the AWS side:

```powershell
aws stepfunctions list-executions --state-machine-arn arn:aws:states:<REGION>:<ACCOUNT_ID>:stateMachine:cloudops-incident --max-results 5 --query "executions[].[name,status]" --output table --region <REGION>
```

## 11. Tag your resources

The agent finds resources by the **`Application`** and **`Environment`** tags, and checks the OS services listed in an instance's **`Services`** tag (comma-separated, e.g. `nginx` or `W3SVC`). EC2 instances must be **SSM-managed**, with the `AmazonSSMManagedInstanceCore` policy on their instance profile, for in-server checks and service restarts.

## 12. Fault drills

### 12.1 Deploy the drill resources

These are a Linux web server (nginx), a Windows web server (IIS), a small database, an ECS service and a Lambda, all tagged `cloudops-drill` / `Build`.

```powershell
aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query "Vpcs[].VpcId" --output text --region <REGION>
aws ec2 describe-subnets --filters Name=default-for-az,Values=true --query "Subnets[].SubnetId" --output text --region <REGION>
cd terraform\drill
Copy-Item terraform.tfvars.example terraform.tfvars
notepad terraform.tfvars      # region, vpc_id, two subnet_ids from the commands above
terraform init
terraform apply               # 18 resources; about 10 minutes (the database is slowest)
terraform output
cd ..\..
```

Wait about 5 minutes for Windows to finish installing IIS. Then confirm both servers are `Online`:

```powershell
aws ssm describe-instance-information --query "InstanceInformationList[].[InstanceId,PingStatus,PlatformType]" --output table --region <REGION>
```

### 12.2 Turn execution on (fixes still need an Approve click)

```powershell
aws ssm put-parameter --name /cloudops/execution_enabled --value true --overwrite --region <REGION>
```

### 12.3 Run the drills

For each drill: run the "Inject" command, raise an incident with **Category** `Infrastructure`, **Application** `cloudops-drill`, **Environment** `Build` and the description shown, then click **Approve fix** when it appears. Set `$L` and `$W` to the two instance ids first:

```powershell
$L = "<linux_instance_id>"; $W = "<windows_instance_id>"   # from terraform output in terraform\drill
```

| # | Inject | Description | Expected |
|---|---|---|---|
| 1 | `aws ec2 stop-instances --instance-ids $L --region <REGION>` | billing website is down | `ec2.start` → Resolved |
| 2 | `aws ssm send-command --instance-ids $L --document-name AWS-RunShellScript --parameters "commands=systemctl stop nginx" --region <REGION>` | billing website not responding | `ec2.restart_service` (nginx) → Resolved |
| 3 | `aws ssm send-command --instance-ids $W --document-name AWS-RunPowerShellScript --parameters "commands=Stop-Service W3SVC -Force" --region <REGION>` | windows website is down | `ec2.restart_service` (W3SVC) → Resolved |
| 4 | `aws lambda update-function-configuration --function-name cloudops-drill-orders --environment "Variables={DRILL_MODE=bug}" --region <REGION>`, then call it 5 times: `aws lambda invoke --function-name cloudops-drill-orders --cli-binary-format raw-in-base64-out --payload '{}' out.json --region <REGION>` | orders API is failing | **No fix**: hand-over with category `application_issue` |
| 5 | `aws lambda put-function-concurrency --function-name cloudops-drill-orders --reserved-concurrent-executions 0 --region <REGION>` | orders API returning 429 too many requests | `lambda.remove_reserved_concurrency` → Resolved (verification waits about 5 min) |

After drill 4, restore the Lambda:

```powershell
aws lambda update-function-configuration --function-name cloudops-drill-orders --environment "Variables={DRILL_MODE=ok}" --region <REGION>
```

**To see the websites in a browser**, temporarily open port 80 to your own IP, then remove the rule:

```powershell
$ip = (Invoke-RestMethod https://checkip.amazonaws.com).Trim()
$sg = aws ec2 describe-security-groups --filters Name=group-name,Values=cloudops-drill --query "SecurityGroups[0].GroupId" --output text --region <REGION>
aws ec2 authorize-security-group-ingress --group-id $sg --protocol tcp --port 80 --cidr "$ip/32" --region <REGION>
aws ec2 describe-instances --instance-ids $L $W --query "Reservations[].Instances[].PublicIpAddress" --output text --region <REGION>
# ...browse to http://<public-ip>/ ...
aws ec2 revoke-security-group-ingress --group-id $sg --protocol tcp --port 80 --cidr "$ip/32" --region <REGION>
```

## 13. Day-to-day operations

| Task | Command |
|---|---|
| Kill switch off (no fixes run, even if approved) | `aws ssm put-parameter --name /cloudops/execution_enabled --value false --overwrite --region <REGION>` |
| Kill switch on | same with `--value true` |
| Change the model | Edit `model_id` in `config\settings.json`, then `cd terraform\agent; terraform apply` |
| Deploy a code change | `.\scripts\build_lambda.ps1`, then `cd terraform\agent; terraform apply` |
| Read the agent's findings for a ticket | `aws dynamodb scan --table-name cloudops-incidents --filter-expression "#n = :n" --expression-attribute-names "{\"#n\":\"number\"}" --expression-attribute-values "{\":n\":{\"S\":\"INC0010001\"}}" --region <REGION>` |
| Full investigation transcripts | `aws s3 ls s3://cloudops-transcripts-<ACCOUNT_ID>-<REGION>/transcripts/ --recursive --region <REGION>` |
| Lambda logs | CloudWatch → Log groups → `/aws/lambda/cloudops-investigate` (and the other `cloudops-*` functions) |
| Pause the drill resources overnight | `aws ec2 stop-instances --instance-ids $L $W`; `aws rds stop-db-instance --db-instance-identifier cloudops-drill-db` (AWS restarts a stopped database after 7 days) |

## 14. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| ServiceNow events never arrive, and the WAF shows blocked requests | The instance's outbound IP is not in `servicenow_egress_cidrs`. Repeat step 6, add the IP(s), then `terraform apply` in `terraform\agent`. |
| Intake returns **401 invalid signature** | `x_cloudops.hmac_secret` does not match the AWS secret. Copy it again (step 9.9). |
| `snow_check_agent.py`: token OK but every call **403** | The OAuth client has no auth scope. Assign `useraccount` (step 9.5). |
| Agent cannot create proposed fixes (**403** on `u_cloudops_proposed_fix`) | Role `u_cloudops_proposed_fix_user` missing on `cloudops.agent` (step 9.8). |
| Fix succeeded but the ticket was not resolved ("rejected resolving") | The instance needs a different resolution code. Set `snow_resolution_code` in `config\settings.json` to a valid incident close code, then `terraform apply`. |
| `RunInstances`: "not eligible for Free Tier" | The account is on the Free Tier plan. Use eligible sizes (step 5). |
| Lambda fix refused: "below its minimum" | Small accounts have only 10 Lambda executions and AWS keeps 10 unreserved. The agent then proposes `remove_reserved_concurrency` instead. |
| Agent says a server is not SSM-managed | Attach `AmazonSSMManagedInstanceCore` to the instance profile and check the instance has a route to SSM (internet or VPC endpoints). |
| Git Bash mangles `/cloudops/...` parameter names | Use PowerShell, or prefix with `MSYS_NO_PATHCONV=1`. |

## 15. Tear down

Remove the drill resources first, then the target roles, then the agent.

```powershell
cd terraform\drill;  terraform destroy; cd ..\..
cd terraform\target; terraform workspace select <REGION>; terraform destroy; cd ..\..
```

The agent stack protects its state table and transcript bucket from accidental deletion. To remove everything:

```powershell
cd terraform\agent
terraform state rm aws_dynamodb_table.state aws_s3_bucket.transcripts
terraform destroy
cd ..\..
aws dynamodb delete-table --table-name cloudops-incidents --region <REGION>
aws s3 rb s3://cloudops-transcripts-<ACCOUNT_ID>-<REGION> --force --region <REGION>
# Secrets are kept for 30 days after deletion; to redeploy sooner, delete them immediately:
aws secretsmanager delete-secret --secret-id cloudops/servicenow --force-delete-without-recovery --region <REGION>
aws secretsmanager delete-secret --secret-id cloudops/hmac --force-delete-without-recovery --region <REGION>
```

In ServiceNow, deactivate the Business Rule `CloudOps incident outbound` and the OAuth client `CloudOps Agent`.
