#!/usr/bin/env bash
# Delete EVERYTHING S1 created in Azure (pay-as-you-go has no hard spending limit: learn.microsoft.com/azure/cost-management-billing/manage/spending-limit) so nothing keeps billing. Deletes the resources INSIDE the
# group but keeps the group itself, because the user's budget alarm (ASSA-budget) is attached to the group.
# Asks before deleting. Recreate later with infra/deploy.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
AZ="${AZ:-az}"
command -v "$AZ" >/dev/null || AZ="/c/Program Files/Microsoft SDKs/Azure/CLI2/wbin/az.cmd"
RG=assa-assessment
echo "This deletes everything inside resource group $RG (the group and its budget stay):"
"$AZ" resource list -g "$RG" --query "[].name" -o tsv
read -r -p "Type the resource group name to confirm: " ok
[ "$ok" = "$RG" ] || { echo "cancelled"; exit 1; }
for round in 1 2 3; do   # the app must go before its environment; retry until the group is empty
  ids=$("$AZ" resource list -g "$RG" --query "[].id" -o tsv)
  [ -z "$ids" ] && break
  "$AZ" resource delete --ids $ids -o none || true
done
"$AZ" resource list -g "$RG" --query "[].name" -o tsv
rm -f .env.azure
echo "deleted"
