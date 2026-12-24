#!/usr/bin/env bash
set -euo pipefail

region="eu-north-1"

put_generated() {
  local name="$1"
  aws ssm put-parameter --region "$region" --name "/jobs/$name" --type SecureString \
    --overwrite --value "$(openssl rand -hex 32)" >/dev/null
  echo "Written /jobs/$name"
}

put_generated session-secret
