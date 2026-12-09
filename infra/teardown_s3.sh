#!/usr/bin/env bash
# Delete ONLY what infra/deploy_s3.sh created: resources named assa-s3-*, the assa-s3:latest image, the
# refunds_s3 database and the assa-s3-app Entra registration. S1 (everything else in the group) is never touched.
# Asks before deleting. The login s3_app stays on the server (it owns nothing once refunds_s3 is gone).
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."
AZ="${AZ:-az}"
command -v "$AZ" >/dev/null || AZ="/c/Program Files/Microsoft SDKs/Azure/CLI2/wbin/az.cmd"
RG=assa-assessment
S1_SUF=$(grep -E '^SUF=' .env.azure | head -1 | cut -d= -f2-)   # read only: S1's registry + server names
ACR=assas1acr$S1_SUF
PG=assa-s1-pg-$S1_SUF
echo "This deletes, in $RG:"
"$AZ" resource list -g "$RG" --query "[?starts_with(name, 'assa-s3-')].name" -o tsv
echo "+ image assa-s3 in $ACR, database refunds_s3 on $PG, Entra app assa-s3-app"
read -r -p "Type s3 to confirm: " ok
[ "$ok" = "s3" ] || { echo "cancelled"; exit 1; }
"$AZ" containerapp delete -g "$RG" -n assa-s3-app --yes -o none 2>/dev/null || true   # the app first
for round in 1 2 3; do
  ids=$("$AZ" resource list -g "$RG" --query "[?starts_with(name, 'assa-s3-')].id" -o tsv)
  [ -z "$ids" ] && break
  "$AZ" resource delete --ids $ids -o none || true
done
"$AZ" acr repository delete -n "$ACR" --repository assa-s3 --yes -o none 2>/dev/null || true
"$AZ" postgres flexible-server db delete -g "$RG" --server-name "$PG" --database-name refunds_s3 --yes -o none 2>/dev/null || true
AAD_APP_ID=$("$AZ" ad app list --display-name assa-s3-app --query "[0].appId" -o tsv)
[ -z "$AAD_APP_ID" ] || "$AZ" ad app delete --id "$AAD_APP_ID"
echo "left in $RG:"
"$AZ" resource list -g "$RG" --query "[].name" -o tsv
rm -f .env.azure.s3
echo "S3 deleted; S1 untouched"
