# CloudOps Agent: setup guide (AWS CloudShell)

This guide sets up the whole CloudOps agent in one AWS sandbox account and one ServiceNow instance, using only **AWS CloudShell** and a browser. Then it proves the setup with fault drills. Follow the steps in order.

- How it works: [`docs/architecture/cloudops-architecture.html`](architecture/cloudops-architecture.html)
- Expected time: about 3 hours (most of it in ServiceNow, step 9).
- Running cost in a sandbox: agent about $0.25/day idle (mostly the WAF), plus a few cents per investigation. Drill resources add about $3–4/day while they run (step 12).

> **Use a sandbox account.** The agent only acts after an approval, but these steps create IAM roles that can restart servers and change Lambda settings in the target account.

### About CloudShell

- CloudShell is a Linux (bash) shell in the AWS console, **already signed in as you**: no access keys and no `aws configure`. Your console user needs admin rights in the sandbox account.
- Only your **home folder (1 GB) survives** a restart; anything installed elsewhere disappears. The helper script `scripts/cloudshell_env.sh` handles this: run it at the start of **every** session (step 2).
- Terraform's AWS provider is several hundred MB, so it is kept in `/tmp` and downloaded again each session (`tfinit`, about a minute). The Terraform **state** lives in an S3 bucket (step 8.0), so it survives CloudShell restarts and can be shared with your team.
- A session closes after about 20–30 minutes without activity. If that happens mid-`apply`, reopen CloudShell, run the session script, `tfinit`, and run the same `tf apply` again.

---

## 0. Fill in your values

You will reuse these values throughout. Write them down before you start.

| Placeholder | Meaning | Example |
|---|---|---|
| `<ACCOUNT_ID>` | AWS sandbox account id (hosts the agent and is also the target). Commands use `$ACCOUNT_ID`, set automatically | `123456789012` |
| `<REGION>` | Home region: the agent, the drills and Bedrock. Commands use `$REGION`, set once in step 2 | `ap-south-1` |
| `<REGIONS>` | Every region the agent manages (searches and fixes): `<REGION>` plus `$OTHER_REGIONS` (step 2). Commands use `$REGIONS` | `ap-south-1`, `ap-southeast-1`, `us-east-1`, `eu-central-1` |
| `<SNOW>` | ServiceNow instance URL, no trailing slash | `https://dev12345.service-now.com` |
| `<SNOW_IP>` | ServiceNow outbound IP, found in step 6 | `148.139.124.20` |
| `<MODEL_ID>` | Bedrock model / inference profile, chosen in step 4 | `apac.amazon.nova-pro-v1:0` |

---

## 1. Open CloudShell and install the tools (once)

In the AWS console, switch to `<REGION>` (top right), then open **CloudShell** (the `>_` icon in the top bar). Check who you are:

```bash
aws sts get-caller-identity
```

It must show `<ACCOUNT_ID>`.

Install **Terraform** into your home folder, so it survives restarts:

```bash
TFV=1.17.3
ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')
mkdir -p ~/bin
curl -sSLo /tmp/tf.zip "https://releases.hashicorp.com/terraform/${TFV}/terraform_${TFV}_linux_${ARCH}.zip"
unzip -o -q /tmp/tf.zip terraform -d ~/bin && rm /tmp/tf.zip
~/bin/terraform version
```

Install **Python 3.12**. CloudShell's default Python is too old:

```bash
sudo dnf install -y python3.12 python3.12-pip
python3.12 --version
```

If `dnf` cannot find `python3.12`, install it with `uv` instead. This puts it in your home folder:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
~/.local/bin/uv python install 3.12
```

In step 2, use `~/.local/bin/uv venv --python 3.12 .venv` instead of `python3.12 -m venv .venv`.

## 2. Get the code (once)

Everything goes in **`~/cloudops-agentic-ai-poc`** (in your CloudShell home folder). The distinct folder name keeps this solution separate from any other CloudOps deployment you already have in the same CloudShell, such as a `cloudops-poc` folder. Never unpack it into another solution's folder.

From GitHub:

```bash
git clone https://github.com/iamsuresharchitect/Agentic-AI-CloudOPS.git ~/cloudops-agentic-ai-poc
cd ~/cloudops-agentic-ai-poc
git checkout feat/poc-phase1
```

Or from the release zip: in CloudShell choose **Actions → Upload file**, pick the zip, then:

```bash
cd ~ && unzip -q ~/cloudops-agent-*.zip && rm ~/cloudops-agent-*.zip
cd ~/cloudops-agentic-ai-poc
```

The zip holds a single top-level folder, `cloudops-agentic-ai-poc`, so it unpacks there and nowhere else.

The zip already contains `build/lambda`, so you can skip step 7 if `pip` cannot reach the internet.

Create the Python environment:

```bash
python3.12 -m venv .venv
. .venv/bin/activate
pip install -q --upgrade pip
pip install -q -e .
```

Optional: install `pip install -e ".[dev]"` and run `python -m pytest -q` (about 5 minutes; all tests should pass). It needs about 400 MB of the 1 GB home folder.

**Write your values once.** Commands in the rest of this guide use `$REGION`, `$OTHER_REGIONS`, `$REGIONS` and `$ACCOUNT_ID`, so you never replace `<REGION>` by hand. Change the two lines below if you deploy elsewhere (`REGION` is the home region, where the agent runs; `OTHER_REGIONS` are the extra regions it manages):

```bash
cat > ~/.cloudops-agentic-ai-poc.env <<'EOF'
REGION=ap-south-1
OTHER_REGIONS="ap-southeast-1 us-east-1 eu-central-1"
EOF
```

**Every new CloudShell session** starts with:

```bash
cd ~/cloudops-agentic-ai-poc && source scripts/cloudshell_env.sh
```

It prints `REGION`, `OTHER_REGIONS` and `ACCOUNT_ID`: check them. After a CloudShell restart this one line is all you need: `tf` (and plain `terraform`) re-initialise each Terraform folder by themselves, and select the `$REGION` workspace in `terraform/target`.

## 3. Region for commands

CloudShell sets `AWS_REGION` to the console's region. Check it matches:

```bash
[ "$AWS_REGION" = "$REGION" ] && echo "OK: $REGION" || echo "Switch the console region to $REGION"
```

## 4. Choose the Bedrock model

List the Nova inference profiles your account can use in `<REGION>`:

```bash
aws bedrock list-inference-profiles --query "inferenceProfileSummaries[?contains(inferenceProfileId,'nova')].[inferenceProfileId,status]" --output table
```

Pick one:

- **`apac.amazon.nova-pro-v1:0`** (recommended, as used in the drills): data stays in Asia-Pacific. In the US use `us.amazon.nova-pro-v1:0`; in the EU use `eu.amazon.nova-pro-v1:0`.
- `global.amazon.nova-2-lite-v1:0`: cheaper, but it processes requests in any region and was less reliable in the drills.

## 5. Write the agent configuration

```bash
cp config/settings.example.json config/settings.json
nano config/settings.json          # Ctrl+O, Enter to save; Ctrl+X to exit
```

Edit these fields. The four fields that say `set-by-deploy` stay as they are; Terraform fills them in.

| Field | Set to |
|---|---|
| `accounts` | `{"Build": "<ACCOUNT_ID>"}` (run `echo $ACCOUNT_ID` to see it) |
| `regions` | Every region in `<REGIONS>`. The example file already lists Mumbai, Singapore, N. Virginia and Frankfurt: `["ap-south-1", "ap-southeast-1", "us-east-1", "eu-central-1"]`. Remove the ones you do not use: each listed region is searched for every incident, and each needs the extra run in step 8b |
| `bedrock_region` | `<REGION>` |
| `model_id` | `<MODEL_ID>` |
| `snow_instance_url` | `<SNOW>` |
| `allowed_instance_types` | Sizes your account allows. Free Tier accounts only allow `t3.micro`, `t3.small`, `c7i-flex.large` (check: `aws ec2 describe-instance-types --filters Name=free-tier-eligible,Values=true --query "InstanceTypes[].InstanceType"`) |

Check that no example value is left:

```bash
grep -nE '<|111111111111|devXXXXX' config/settings.json && echo "STOP: replace these" || echo "settings OK"
```

Check the model works (one tiny call, a fraction of a cent):

```bash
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

```bash
bash scripts/build_lambda.sh
```

Expected: `built build/lambda (about 14M)`.

## 8. Deploy the AWS side (Terraform)

Deploy the agent stack **first**. The target roles trust the agent's roles, so those roles must already exist. Always use `tf` (from the session script) rather than plain `terraform`.

**Before the first deploy, check for name clashes** with any other deployment in the account (read-only, about 30 seconds). Pass the home region first, then the other regions in `<REGIONS>`:

```bash
bash scripts/preflight_names.sh $REGION $OTHER_REGIONS
```

Every line must say `CLEAR`. It checks the exact names this solution creates (IAM roles `CloudOps*`, Lambda functions `cloudops-intake` and so on, the `cloudops-incident` state machine, `cloudops/*` secrets, the `cloudops-tfstate-…` bucket, SSM documents `CloudOps-*`), so another solution's resources such as `cloudops-poc-*` do not match. If any line says `CLASH`, stop: those names already belong to another deployment in this account. Terraform would refuse to create them, and you should find out who owns them before going further.

### 8.0 State bucket (once per account)

Terraform state for all stacks is kept in one S3 bucket. It is versioned, encrypted, private and TLS-only, and uses S3's built-in locking.

```bash
cd ~/cloudops-agentic-ai-poc/terraform/bootstrap
echo "region = \"$REGION\"" > terraform.tfvars
tf apply                       # 5 to add
cd ~/cloudops-agentic-ai-poc
B=cloudops-tfstate-$ACCOUNT_ID-$REGION
for s in agent target drill; do
  sed -e "s/cloudops-tfstate-111111111111-ap-south-1/$B/" -e "s/\"ap-south-1\"/\"$REGION\"/" terraform/$s/backend.hcl.example > terraform/$s/backend.hcl
done
grep -H "bucket\|region" terraform/*/backend.hcl     # your bucket and region, no 111111111111
```

The bootstrap stack's own small state stays in `terraform/bootstrap/terraform.tfstate` in your home folder. `tfinit` picks up each stack's `backend.hcl` automatically.

### 8a. Agent stack

```bash
cd ~/cloudops-agentic-ai-poc/terraform/agent
sed "s/\"ap-south-1\"/\"$REGION\"/" terraform.tfvars.example > terraform.tfvars
nano terraform.tfvars          # servicenow_egress_cidrs = ["<SNOW_IP>/32"] from step 6; alert_email = "team@company.com"
grep -q "203.0.113" terraform.tfvars && echo "STOP: replace the example IP" || echo "tfvars OK"
tf plan -out tfplan            # expect about 62 to add (63 with alert_email), 0 to change, 0 to destroy
tf apply tfplan
tf output
cd ~/cloudops-agentic-ai-poc
```

Keep the outputs: `intake_url`, `approval_url`, `hmac_secret_name`, `servicenow_secret_name`, `dashboard_url`.

**Alerts:** if you set `alert_email`, AWS sends a "Subscription Confirmation" email: click **Confirm subscription**, or you will get no alarms. The alarms cover failed or timed-out workflows, Lambda errors and throttles, and Bedrock throttling. `dashboard_url` opens the `cloudops-agent` CloudWatch dashboard.

### 8b. Target roles and SSM documents

```bash
cd ~/cloudops-agentic-ai-poc/terraform/target
sed -e "s/\"ap-south-1\"/\"$REGION\"/" -e "s/111111111111/$ACCOUNT_ID/" terraform.tfvars.example > terraform.tfvars
cat terraform.tfvars           # region = your REGION, agent_account_id = your ACCOUNT_ID, create_roles = true
tf workspace select -or-create $REGION
tf plan -out tfplan            # expect 13 to add
tf apply tfplan
cd ~/cloudops-agentic-ai-poc
```

Each region has its own workspace. After a CloudShell restart, `tf` selects `$REGION` again by itself.

For **each region in `$OTHER_REGIONS`**, add an SSM-documents-only run. The IAM roles are global and already exist, so `create_roles=false`. Each run asks for `yes` and expects 8 to add (the CloudOps SSM documents):

```bash
cd ~/cloudops-agentic-ai-poc/terraform/target
for r in $OTHER_REGIONS; do
  tf workspace select -or-create $r
  tf apply -var region=$r -var create_roles=false     # check: 8 to add, then type yes
done
tf workspace select $REGION
cd ~/cloudops-agentic-ai-poc
```

Check that every region has the documents:

```bash
for r in $REGIONS; do
  echo "$r: $(aws ssm list-documents --region $r --filters Key=Owner,Values=Self --query "length(DocumentIdentifiers[?starts_with(Name,'CloudOps-')])")"
done
```

To add a region later: add it to `regions` in `config/settings.json`, redeploy the agent stack (step 8a, `tf apply` in `terraform/agent`), then run the loop above for that region only.

### 8c. Quick checks

```bash
# The firewall blocks everyone except ServiceNow: expect 403
curl -s -o /dev/null -w "%{http_code}\n" -X POST "$(cd ~/cloudops-agentic-ai-poc/terraform/agent && tf output -raw intake_url)"
# Kill switch exists and is off
aws ssm get-parameter --name /cloudops/execution_enabled --query Parameter.Value --output text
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

In CloudShell (paste each value when asked; the secret is hidden):

```bash
bash scripts/store_snow_secret.sh $REGION
```

Expected: a table with `cloudops/servicenow` and **Stored.**

Check that the agent can log in to ServiceNow and read what it needs:

```bash
python scripts/snow_check_agent.py <SNOW> $REGION
```

Expected: `OAuth token: OK`, then four `OK` lines.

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

Open each link and click **Submit**. Use the URLs from `tf output` in step 8a.

- `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.intake_url^type=string^value=<intake_url>`
- `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.approval_url^type=string^value=<approval_url>`
- `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.techops_group^type=string^value=TechOPS%20Server%20Engineer%20Team`
- `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.trigger_category^type=string^value=Infrastructure`

**Signing secret.** In the AWS console, open **Secrets Manager → `cloudops/hmac` → Retrieve secret value**, and copy the value. Then open `<SNOW>/sys_properties.do?sys_id=-1&sysparm_query=name=x_cloudops.hmac_secret^type=string`, paste into **Value**, set **Read roles** to `admin`, and click **Submit**.

### 9.10 Scripts

Copy each file's full content into the Script field, replacing the template text. To show a file in CloudShell, run `cat servicenow/script_include/CloudOpsAgentApi.js`, then select and copy the output. Or open the file on GitHub, in the `feat/poc-phase1` branch, and copy it from there.

1. **Script Include**: open `<SNOW>/sys_script_include.do?sys_id=-1&sysparm_query=name=CloudOpsAgentApi` and paste `servicenow/script_include/CloudOpsAgentApi.js`. **Submit**.
2. **Business Rule**: open `<SNOW>/sys_script.do?sys_id=-1&sysparm_query=name=CloudOps%20incident%20outbound^collection=incident^when=after^action_insert=true^action_update=true^advanced=true^order=1000`. On the **Advanced** tab, paste `servicenow/business_rule/cloudops_incident_outbound.js`. **Submit**.
3. **Approve button**: open `<SNOW>/sys_ui_action.do?sys_id=-1&sysparm_query=name=Approve%20fix^table=incident^action_name=cloudops_approve_fix^form_button=true^show_update=true^active=true` and set Condition to:
   ```
   new CloudOpsAgentApi().isTechOps() && new CloudOpsAgentApi().hasPendingFix(current.getUniqueValue())
   ```
   Paste `servicenow/ui_action/approve_fix.js` into Script. **Submit**.
4. **Reject button**: same as step 3, using `name=Reject%20fix^…^action_name=cloudops_reject_fix` and `servicenow/ui_action/reject_fix.js`.
5. **Re-investigate button**: open `<SNOW>/sys_ui_action.do?sys_id=-1&sysparm_query=name=Re-investigate^table=incident^action_name=cloudops_reinvestigate^form_button=true^show_update=true^active=true` and set Condition to:
   ```
   new CloudOpsAgentApi().isTechOps() && !new CloudOpsAgentApi().hasPendingFix(current.getUniqueValue()) && current.getValue('category') == gs.getProperty('x_cloudops.trigger_category', 'Infrastructure')
   ```
   Paste `servicenow/ui_action/reinvestigate.js` into Script. **Submit**. TechOPS engineers use it to start a fresh investigation, for example after a hand-over or when the situation has changed. Comments never restart the agent.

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

```bash
aws stepfunctions list-executions --state-machine-arn arn:aws:states:$REGION:$ACCOUNT_ID:stateMachine:cloudops-incident --max-results 5 --query "executions[].[name,status]" --output table
python scripts/show_incident.py <INCIDENT_NUMBER>
```

## 11. Tag your resources

The agent finds resources by the **`Application`** and **`Environment`** tags, and checks the OS services listed in an instance's **`Services`** tag (comma-separated, e.g. `nginx` or `W3SVC`).

The agent may only **change** resources that opt in with the tag **`cloudops:managed=true`**: EC2 instances, their EBS volumes (for disk growth), ECS services, RDS databases and Lambda functions. Without it, the agent still investigates and explains, but every fix is refused, by IAM and by the agent itself ("not tagged cloudops:managed=true"). To opt in an instance and its volumes:

```bash
aws ec2 create-tags --resources <instance-id> <volume-id> --tags Key=cloudops:managed,Value=true
```

 EC2 instances must be **SSM-managed**, with the `AmazonSSMManagedInstanceCore` policy on their instance profile, for in-server checks and service restarts.

## 12. Fault drills

### 12.1 Deploy the drill resources

These are a Linux web server (nginx), a Windows web server (IIS), a small database, an ECS service and a Lambda, all tagged `cloudops-drill` / `Build`.

They go into the account's **default VPC** (two of its default subnets, which have outbound internet for SSM, nginx and the ECS image). Check it exists:

```bash
aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query "Vpcs[].VpcId" --output text   # prints vpc-...
```

If it prints nothing, there is no default VPC: set `vpc_id` and two `subnet_ids` with outbound internet in `terraform.tfvars` (see the comments in it).

```bash
cd ~/cloudops-agentic-ai-poc/terraform/drill
sed "s/\"ap-south-1\"/\"$REGION\"/" terraform.tfvars.example > terraform.tfvars
tf plan -out tfplan            # expect 18 to add
tf apply tfplan                # about 10 minutes (the database is slowest)
L=$(tf output -raw linux_instance_id); W=$(tf output -raw windows_instance_id); echo "$L $W"
cd ~/cloudops-agentic-ai-poc
```

Wait about 5 minutes for Windows to finish installing IIS. Then confirm both servers are `Online`:

```bash
aws ssm describe-instance-information --query "InstanceInformationList[].[InstanceId,PingStatus,PlatformType]" --output table
```

### 12.2 Turn execution on (fixes still need an Approve click)

```bash
aws ssm put-parameter --name /cloudops/execution_enabled --value true --overwrite
```

### 12.3 Run the drills

For each drill: run the "Inject" command, raise an incident with **Category** `Infrastructure`, **Application** `cloudops-drill`, **Environment** `Build` and the description shown, then click **Approve fix** when it appears. `$L` and `$W` are the instance ids from step 12.1; in a new session, set them again with `cd terraform/drill && L=$(tf output -raw linux_instance_id); W=$(tf output -raw windows_instance_id); cd ~/cloudops-agentic-ai-poc`.

| # | Inject | Description | Expected |
|---|---|---|---|
| 1 | `aws ec2 stop-instances --instance-ids $L` | billing website is down | `ec2.start` → Resolved |
| 2 | `aws ssm send-command --instance-ids $L --document-name AWS-RunShellScript --parameters 'commands=["systemctl stop nginx"]'` | billing website not responding | `ec2.restart_service` (nginx) → Resolved |
| 3 | `aws ssm send-command --instance-ids $W --document-name AWS-RunPowerShellScript --parameters 'commands=["Stop-Service W3SVC -Force"]'` | windows website is down | `ec2.restart_service` (W3SVC) → Resolved |
| 4 | `aws lambda update-function-configuration --function-name cloudops-drill-orders --environment "Variables={DRILL_MODE=bug}"`, then `for i in 1 2 3 4 5; do aws lambda invoke --function-name cloudops-drill-orders --cli-binary-format raw-in-base64-out --payload '{}' /tmp/out.json; done` | orders API is failing | **No fix**: hand-over with category `application_issue` |
| 5 | `aws lambda put-function-concurrency --function-name cloudops-drill-orders --reserved-concurrent-executions 0` | orders API returning 429 too many requests | `lambda.remove_reserved_concurrency` → Resolved (verification waits about 5 min) |

After drill 4, restore the Lambda:

```bash
aws lambda update-function-configuration --function-name cloudops-drill-orders --environment "Variables={DRILL_MODE=ok}"
```

**To see the drill websites in your browser:** first open https://checkip.amazonaws.com **in your browser** to get your own public IP (CloudShell's IP is different). Then temporarily open port 80 to that IP, and remove the rule afterwards:

```bash
MYIP=<your-browser-ip>
SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values=cloudops-drill --query "SecurityGroups[0].GroupId" --output text)
aws ec2 authorize-security-group-ingress --group-id $SG --protocol tcp --port 80 --cidr $MYIP/32
aws ec2 describe-instances --instance-ids $L $W --query "Reservations[].Instances[].PublicIpAddress" --output text
# ...browse to http://<public-ip>/ ...
aws ec2 revoke-security-group-ingress --group-id $SG --protocol tcp --port 80 --cidr $MYIP/32
```

## 13. Day-to-day operations

| Task | Command |
|---|---|
| Kill switch off (no fixes run, even if approved) | `aws ssm put-parameter --name /cloudops/execution_enabled --value false --overwrite` |
| Kill switch on | same with `--value true` |
| Show what the agent recorded for a ticket | `python scripts/show_incident.py INC0010001` |
| Follow the agent's logs | `aws logs tail /cloudops/lambda/investigate --since 1h --follow` (also `intake`, `execute`, `closeout`, `approval-callback`; kept 30 days) |
| See the agent's health | `cd terraform/agent && tf output -raw dashboard_url` (CloudWatch dashboard `cloudops-agent`) |
| Which alarms are firing | `aws cloudwatch describe-alarms --alarm-name-prefix cloudops- --state-value ALARM --query "MetricAlarms[].AlarmName"` |
| Full investigation transcripts | `aws s3 ls s3://cloudops-transcripts-$ACCOUNT_ID-$REGION/transcripts/ --recursive` |
| Change the model | Edit `model_id` in `config/settings.json`, then `cd terraform/agent && tfinit && tf apply` |
| Deploy a code change | `git pull`, `bash scripts/build_lambda.sh`, then `cd terraform/agent && tfinit && tf apply` |
| Pause the drill resources overnight | `aws ec2 stop-instances --instance-ids $L $W`; `aws rds stop-db-instance --db-instance-identifier cloudops-drill-db` (AWS restarts a stopped database after 7 days) |

## 14. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `terraform: command not found`, or `python` is the old version | You did not start the session with `source scripts/cloudshell_env.sh`. |
| `No space left on device` | You ran plain `terraform`, which put the provider in your home folder. Remove `terraform/*/.terraform` and use `tf` / `tfinit`. |
| Terraform says the workspace or providers are missing after a restart | Run `source scripts/cloudshell_env.sh` in the project folder; `tf` then re-initialises by itself. To force it: `tfinit` (in `terraform/target` also `tf workspace select $REGION`). |
| ServiceNow events never arrive, and the WAF shows blocked requests | The instance's outbound IP is not in `servicenow_egress_cidrs`. Repeat step 6, add the IP(s) to `terraform/agent/terraform.tfvars`, then `tf apply`. |
| Intake returns **401 invalid signature** | `x_cloudops.hmac_secret` does not match the AWS secret. Copy it again (step 9.9). |
| `snow_check_agent.py`: token OK but every call **403** | The OAuth client has no auth scope. Assign `useraccount` (step 9.5). |
| Agent cannot create proposed fixes (**403** on `u_cloudops_proposed_fix`) | Role `u_cloudops_proposed_fix_user` missing on `cloudops.agent` (step 9.8). |
| Fix succeeded but the ticket was not resolved ("rejected resolving") | The instance needs a different resolution code. Set `snow_resolution_code` in `config/settings.json` to a valid incident close code, then `tf apply` in `terraform/agent`. |
| `RunInstances`: "not eligible for Free Tier" | The account is on the Free Tier plan. Use eligible sizes (step 5). |
| Lambda fix refused: "below its minimum" | Small accounts have only 10 Lambda executions and AWS keeps 10 unreserved. The agent then proposes `remove_reserved_concurrency` instead. |
| Agent says a server is not SSM-managed | Attach `AmazonSSMManagedInstanceCore` to the instance profile and check the instance has a route to SSM (internet or VPC endpoints). |

## 15. Tear down

Remove the drill resources first, then the target roles, then the agent.

```bash
cd ~/cloudops-agentic-ai-poc/terraform/drill  && tfinit && tf destroy
cd ~/cloudops-agentic-ai-poc/terraform/target && for r in $OTHER_REGIONS $REGION; do tf workspace select $r && tf destroy -var region=$r; done
```

The agent stack protects its state table and transcript bucket from accidental deletion. To remove everything:

```bash
cd ~/cloudops-agentic-ai-poc/terraform/agent && tfinit
tf state rm aws_dynamodb_table.state aws_s3_bucket.transcripts
tf destroy
aws dynamodb delete-table --table-name cloudops-incidents
aws s3 rb s3://cloudops-transcripts-$ACCOUNT_ID-$REGION --force
# Secrets are kept for 30 days after deletion; to redeploy sooner, delete them immediately:
aws secretsmanager delete-secret --secret-id cloudops/servicenow --force-delete-without-recovery
aws secretsmanager delete-secret --secret-id cloudops/hmac --force-delete-without-recovery
```

The state bucket (`terraform/bootstrap`) is protected the same way. Delete it last, if at all: `aws s3 rb s3://<state-bucket> --force` removes it, but versioned buckets also need their old versions deleted first, which is easiest from the S3 console with **Empty**.

In ServiceNow, deactivate the Business Rule `CloudOps incident outbound` and the OAuth client `CloudOps Agent`.
