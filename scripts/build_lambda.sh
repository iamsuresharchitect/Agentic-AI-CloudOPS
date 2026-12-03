#!/usr/bin/env bash
# Build the Lambda code bundle (Linux wheels + src/cloudops) into build/lambda. Works in CloudShell, Linux and Git Bash.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-$(command -v python3 || command -v python)}"
rm -rf build/lambda && mkdir -p build/lambda
"$PY" -m pip install --quiet --target build/lambda --platform manylinux2014_x86_64 --implementation cp \
  --python-version 3.12 --only-binary=:all: "pydantic>=2.6" "httpx>=0.27" "pyyaml>=6"
cp -r src/cloudops build/lambda/
find build/lambda -type d -name __pycache__ -prune -exec rm -rf {} +
ls build/lambda/pydantic_core/*.so >/dev/null 2>&1 || { echo "pydantic_core Linux binary missing" >&2; exit 1; }
echo "built build/lambda ($(du -sh build/lambda | cut -f1))"
