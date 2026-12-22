#!/usr/bin/env bash
set -euo pipefail

region="eu-north-1"

put_generated() {
  local name="$1"
  aws ssm put-parameter --region "$region" --name "/jobs/$name" --type SecureString \
    --overwrite --value "$(openssl rand -hex 32)" >/dev/null
  echo "Written /jobs/$name"
}

put_from_env() {
  local name="$1"
  local env_name="$2"
  local required="$3"
  local value="${!env_name-}"
  if [[ -z "$value" ]]; then
    if [[ "$required" == "required" ]]; then
      echo "Set $env_name to write /jobs/$name" >&2
      exit 1
    fi
    echo "Skipping /jobs/$name because $env_name is unset"
    return
  fi
  aws ssm put-parameter --region "$region" --name "/jobs/$name" --type SecureString \
    --overwrite --value "$value" >/dev/null
  echo "Written /jobs/$name"
}

put_generated session-secret
put_from_env google-client-id GOOGLE_CLIENT_ID required
put_from_env google-client-secret GOOGLE_CLIENT_SECRET required
put_from_env owner-email OWNER_EMAIL optional
