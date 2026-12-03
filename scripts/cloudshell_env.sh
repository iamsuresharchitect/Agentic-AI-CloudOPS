# Source this at the start of every CloudShell session:   source scripts/cloudshell_env.sh
# - puts ~/bin (Terraform) and the Python venv on PATH
# - keeps Terraform's large provider downloads in /tmp (CloudShell keeps only 1 GB of $HOME); state stays in $HOME
# - provides `tf`, a terraform wrapper with a per-stack data dir, and `tfinit` to (re)initialise a stack
export PATH="$HOME/bin:$PATH"
export TF_PLUGIN_CACHE_DIR=/tmp/tf-plugin-cache
mkdir -p "$TF_PLUGIN_CACHE_DIR"
_repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$_repo/.venv/bin/activate" ] && . "$_repo/.venv/bin/activate"
export CLOUDOPS_CONFIG="$_repo/config/settings.json"
tf() { TF_DATA_DIR="/tmp/tfdata/$(basename "$PWD")" terraform "$@"; }
tfinit() { tf init -input=false -no-color | tail -1; }
echo "CloudOps env ready: terraform=$(command -v terraform || echo MISSING) python=$(command -v python || echo MISSING) region=${AWS_REGION:-unset}"
