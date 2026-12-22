#!/usr/bin/env bash
set -euo pipefail

for name in ops-token user-secret; do
  aws ssm put-parameter --region eu-north-1 --name "/jobs/$name" --type SecureString \
    --overwrite --value "$(openssl rand -hex 32)" >/dev/null
  echo "Written /jobs/$name"
done
