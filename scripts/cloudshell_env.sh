# Source this at the start of every CloudShell session (from the repository root):
#     source scripts/cloudshell_env.sh
# - loads your values (REGION, OTHER_REGIONS) from ~/.cloudops-agentic-ai-poc.env and sets REGIONS, ACCOUNT_ID
# - puts ~/bin (Terraform) on PATH and activates the Python venv
# - reinstalls Python 3.12 if CloudShell was restarted (only $HOME survives a restart)
# - keeps Terraform's large provider downloads in /tmp (CloudShell keeps only 1 GB of $HOME); state lives in S3
# - defines `tf` (terraform with a per-stack data dir in /tmp) and `tfinit`. After a CloudShell restart `tf`
#   re-initialises the stack by itself and, in terraform/target, selects the $REGION workspace again.
#   Plain `terraform` is routed through `tf` too, so both work.
export PATH="$HOME/bin:$PATH"
if ! command -v python3.12 >/dev/null 2>&1; then
  echo "Installing Python 3.12 (CloudShell was restarted)..."
  sudo dnf install -y -q python3.12 python3.12-pip >/dev/null 2>&1 || echo "Could not install python3.12 with dnf - see docs/SETUP.md step 1"
fi
export TF_PLUGIN_CACHE_DIR=/tmp/tf-plugin-cache
mkdir -p "$TF_PLUGIN_CACHE_DIR"
_repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$_repo/.venv/bin/activate" ] && . "$_repo/.venv/bin/activate"
export CLOUDOPS_CONFIG="$_repo/config/settings.json"

# Your values (written once in docs/SETUP.md step 2)
_envfile="$HOME/.cloudops-agentic-ai-poc.env"
[ -f "$_envfile" ] && . "$_envfile"
export REGION="${REGION:-${AWS_REGION:-ap-south-1}}"
export OTHER_REGIONS="${OTHER_REGIONS:-}"
export REGIONS="$REGION${OTHER_REGIONS:+ $OTHER_REGIONS}"
export ACCOUNT_ID="${ACCOUNT_ID:-$(aws sts get-caller-identity --query Account --output text 2>/dev/null)}"

_tfdir() { echo "/tmp/tfdata/cloudops-agentic-ai-poc/$(basename "$PWD")"; }
tf() {
  local d; d="$(_tfdir)"
  if [ "${1:-}" != "init" ] && ls ./*.tf >/dev/null 2>&1 && [ ! -d "$d/providers" ]; then
    echo "(new CloudShell session: running tfinit for $(basename "$PWD") first)"
    tfinit || return 1
    if [ "$(basename "$PWD")" = "target" ] && [ "${1:-}" != "workspace" ]; then
      TF_DATA_DIR="$d" command terraform workspace select -or-create "$REGION" >/dev/null && echo "(workspace $REGION selected)"
    fi
  fi
  TF_DATA_DIR="$d" command terraform "$@"
}
terraform() { tf "$@"; }
tfinit() {
  if [ -f backend.hcl ]; then tf init -input=false -no-color -backend-config=backend.hcl | tail -1
  else tf init -input=false -no-color | tail -1; fi
}
echo "CloudOps agentic AI PoC env ready ($_repo) | terraform: $([ -x "$HOME/bin/terraform" ] && echo "$HOME/bin/terraform" || echo MISSING) | python: $(command -v python || echo MISSING)"
echo "REGION=$REGION | OTHER_REGIONS=${OTHER_REGIONS:-none} | ACCOUNT_ID=${ACCOUNT_ID:-unknown} | console region: ${AWS_REGION:-unset}"
[ -f "$_envfile" ] || echo "Note: $_envfile not found - write it as in docs/SETUP.md step 2."
[ -n "${AWS_REGION:-}" ] && [ "$AWS_REGION" != "$REGION" ] && echo "WARNING: the console region ($AWS_REGION) is not REGION ($REGION). Switch the console region, or fix $_envfile."
true
