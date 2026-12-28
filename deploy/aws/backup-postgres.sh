#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
set -a
source ./.env
set +a
: "${AWS_S3_BUCKET:?Set AWS_S3_BUCKET in .env}"
: "${AWS_REGION:=ap-south-1}"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
docker compose exec -T postgres pg_dump -U tax -d tax -Fc > "$tmp"
aws s3 cp "$tmp" "s3://${AWS_S3_BUCKET}/backups/postgres-${stamp}.dump" --region "$AWS_REGION" --sse AES256
echo "Encrypted-at-rest S3 backup uploaded: postgres-${stamp}.dump"
