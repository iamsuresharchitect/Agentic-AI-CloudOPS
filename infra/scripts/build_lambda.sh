#!/usr/bin/env bash
# Build the Lambda code bundle (Linux wheels) into build/lambda.
set -euo pipefail
cd "$(dirname "$0")/../.."
rm -rf build/lambda && mkdir -p build/lambda
python -m pip install --quiet --target build/lambda --platform manylinux2014_x86_64 --implementation cp \
  --python-version 3.12 --only-binary=:all: "pydantic>=2.6" "httpx>=0.27" "pyyaml>=6"
cp -r src/cloudops build/lambda/
echo "built build/lambda"
