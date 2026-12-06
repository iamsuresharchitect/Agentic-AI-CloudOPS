# Source this at the start of every CloudShell session (from the repository root):
#     source scripts/cloudshell_env.sh
# - puts ~/bin (Terraform) on PATH and activates the Python venv
# - reinstalls Python 3.12 if CloudShell was restarted (only $HOME survives a restart)
# - keeps Terraform's large provider downloads in /tmp (CloudShell keeps only 1 GB of $HOME); state lives in S3
# - defines `tf` (terraform with a per-stack data dir in /tmp) and `tfinit` (re)initialise the current stack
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
tf() { TF_DATA_DIR="/tmp/tfdata/cloudops-agentic-ai-poc/$(basename "$PWD")" terraform "$@"; }   # own folder: never shares data with another solution
tfinit() {
  if [ -f backend.hcl ]; then tf init -input=false -no-color -backend-config=backend.hcl | tail -1
  else tf init -input=false -no-color | tail -1; fi
}
echo "CloudOps agentic AI PoC env ready ($_repo) | terraform: $(command -v terraform || echo MISSING) | python: $(command -v python || echo MISSING) | region: ${AWS_REGION:-unset}"
