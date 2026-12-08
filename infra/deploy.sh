#!/usr/bin/env bash
# Ticket 17: create everything for S1 in Azure, from nothing, with the smallest sizes.
# Rerunnable: names are saved in .env.azure (gitignored) and reused; existing resources are updated, not duplicated.
# Needs: Azure CLI, `az login`, OPENROUTER_API_KEY in .env, Python deps installed (for the one-time seed).
# Sources: learn.microsoft.com/azure/container-apps/quickstart-code-to-cloud (ACR build + containerapp create),
#          learn.microsoft.com/cli/azure/postgres/flexible-server (Burstable B1ms).
# Ticket 18 (PDF D2/D3): every secret lives in Key Vault and the app reads it
# with its own managed identity (role "Key Vault Secrets User" only); images are pulled with that identity too
# (no registry password); logs go to Application Insights; the app logs in to Postgres as a user that can't
# change or empty tables. Sources: learn.microsoft.com/azure/container-apps/manage-secrets (keyvaultref),
# .../container-apps/managed-identity-image-pull, .../key-vault/general/rbac-guide,
# .../azure-monitor/app/opentelemetry-enable?tabs=python.
set -euo pipefail
export PYTHONIOENCODING=utf-8   # Azure CLI on Windows crashes printing build logs in cp1252 (seen 2026-12-08)
export MSYS_NO_PATHCONV=1      # Git Bash would turn Azure ids like /subscriptions/... into C:/Program Files/Git/... (seen 2026-12-08)
cd "$(dirname "$0")/.."
AZ="${AZ:-az}"
command -v "$AZ" >/dev/null || AZ="/c/Program Files/Microsoft SDKs/Azure/CLI2/wbin/az.cmd"

RG=assa-assessment
LOC=northeurope   # West Europe refused new subscriptions on 2026-12-08 (RequestDisallowedByAzure, aka.ms/locationineligible);
                  # North Europe = its Microsoft paired region; checked first with `az deployment group validate`
STATE=.env.azure
[ -f "$STATE" ] || {   # first run: pick globally unique names + a random DB password, keep them locally
  SUF=$(python -c "import secrets;print(secrets.token_hex(3))")
  { echo "SUF=$SUF"
    echo "PG_PASS=$(python -c "import secrets;print('Aa1-' + secrets.token_urlsafe(18))")"; } > "$STATE"
}
grep -q "^APP_DB_PASS=" "$STATE" || \
  echo "APP_DB_PASS=$(python -c "import secrets;print('Aa1-' + secrets.token_urlsafe(18))")" >> "$STATE"
source "$STATE"
ACR=assas1acr$SUF            # registry names: letters and digits only
PG=assa-s1-pg-$SUF
ENV=assa-s1-env
APP=assa-s1-app
KV=assa-s1-kv-$SUF           # Key Vault: 3-24 letters, digits, hyphens
# Built-in role ids (learn.microsoft.com/azure/role-based-access-control/built-in-roles): az.cmd on Windows
# breaks on quoted names with spaces, so ids are used: b86a8fe4..=Key Vault Secrets Officer,
# 4633458b..=Key Vault Secrets User, 7f951dda..=AcrPull (checked with az role definition list, 2026-12-08)
LAW=assa-s1-logs             # Log Analytics workspace behind Application Insights
AI=assa-s1-insights
PG_USER=refunds              # admin: used only by this script (schema + seed + grants)
APP_DB_USER=claims_app       # what the app logs in as (ticket 18)
DB=refunds
KEY=$(grep -E '^OPENROUTER_API_KEY=' .env | cut -d= -f2-)
[ -n "$KEY" ] || { echo "OPENROUTER_API_KEY missing in .env"; exit 1; }

echo "== 1/10 switch on the Azure services we use (free, one-time)"
for p in Microsoft.App Microsoft.OperationalInsights Microsoft.DBforPostgreSQL Microsoft.ContainerRegistry \
         Microsoft.KeyVault Microsoft.Insights; do
  "$AZ" provider register -n "$p" --wait -o none
done

echo "== 2/10 container registry (Basic, no admin password: the app pulls with its identity) + build the image"
"$AZ" acr create -g "$RG" -n "$ACR" -l "$LOC" --sku Basic -o none
"$AZ" acr build -r "$ACR" -t assa-s1:latest . --no-logs -o none   # waits; logs: az acr task logs

echo "== 3/10 Postgres flexible server (Burstable B1ms, 32 GiB, v16)"
"$AZ" postgres flexible-server show -g "$RG" -n "$PG" -o none 2>/dev/null || \
"$AZ" postgres flexible-server create -g "$RG" -n "$PG" -l "$LOC" --tier Burstable --sku-name Standard_B1ms \
  --storage-size 32 --version 16 --admin-user "$PG_USER" --admin-password "$PG_PASS" \
  --public-access 0.0.0.0 --yes -o none     # 0.0.0.0 = only Azure services may connect
# CLI 2.94: --database-name on create is only for elastic clusters, so the database is made separately
"$AZ" postgres flexible-server db show -g "$RG" --server-name "$PG" --name "$DB" -o none 2>/dev/null || "$AZ" postgres flexible-server db create -g "$RG" --server-name "$PG" --name "$DB" -o none
DB_HOST="$PG.postgres.database.azure.com:5432/$DB?sslmode=require"
DB_URL="postgresql://$PG_USER:$PG_PASS@$DB_HOST"
APP_DB_URL="postgresql://$APP_DB_USER:$APP_DB_PASS@$DB_HOST"

echo "== 4/10 load the sample data once + create the app's own database user (this machine's IP is let in, then removed)"
MYIP=$(curl -s https://api.ipify.org)
"$AZ" postgres flexible-server firewall-rule create -g "$RG" --server-name "$PG" --name seed-from-laptop \
  --start-ip-address "$MYIP" --end-ip-address "$MYIP" -o none
# importing app.workflow as admin also creates LangGraph's tables (the app itself runs with DB_SETUP=0)
DATABASE_URL="$DB_URL" AI_MODE=stub python -c "import app.workflow; from app import db; db.reset_and_seed(); print('seeded')"
# ticket 20 story 37: the 12 answer-key customers' claims through the real workflow, so staff open a real queue
DATABASE_URL="$DB_URL" AI_MODE=real python -m app.demo_fill
DATABASE_URL="$DB_URL" APP_DB_USER="$APP_DB_USER" APP_DB_PASS="$APP_DB_PASS" \
  python -c "import os; from app import db; db.grant_app_user(os.environ['APP_DB_USER'], os.environ['APP_DB_PASS']); print('app user ok')"
"$AZ" postgres flexible-server firewall-rule delete -g "$RG" --server-name "$PG" --name seed-from-laptop --yes -o none

echo "== 5/10 Application Insights (on its own Log Analytics workspace, 30-day retention)"
"$AZ" monitor log-analytics workspace show -g "$RG" -n "$LAW" -o none 2>/dev/null || \
"$AZ" monitor log-analytics workspace create -g "$RG" -n "$LAW" -l "$LOC" --retention-time 30 -o none
LAW_ID=$("$AZ" monitor log-analytics workspace show -g "$RG" -n "$LAW" --query id -o tsv)
"$AZ" monitor app-insights component show -g "$RG" -a "$AI" -o none 2>/dev/null || \
"$AZ" monitor app-insights component create -g "$RG" -a "$AI" -l "$LOC" --workspace "$LAW_ID" --application-type web -o none
AI_CONN=$("$AZ" monitor app-insights component show -g "$RG" -a "$AI" --query connectionString -o tsv)

echo "== 6/10 Key Vault (access by Azure roles) + the 4 secrets"
"$AZ" keyvault show -g "$RG" -n "$KV" -o none 2>/dev/null || \
"$AZ" keyvault create -g "$RG" -n "$KV" -l "$LOC" --enable-rbac-authorization true -o none
KV_ID=$("$AZ" keyvault show -g "$RG" -n "$KV" --query id -o tsv)
ME=$("$AZ" ad signed-in-user show --query id -o tsv)
"$AZ" role assignment create --assignee-object-id "$ME" --assignee-principal-type User \
  --role b86a8fe4-44ce-4948-aee5-eccb2c155cd7 --scope "$KV_ID" -o none   # you, to write the secrets
put_secret() {   # role assignments can take a few minutes to apply, so retry
  for i in 1 2 3 4 5 6 7 8 9 10; do
    "$AZ" keyvault secret set --vault-name "$KV" -n "$1" --value "$2" -o none 2>/dev/null && return 0
    echo "   waiting for Key Vault access ($i)"; sleep 30
  done
  echo "could not write secret $1"; exit 1
}
put_secret db-url "$APP_DB_URL"
put_secret openrouter-key "$KEY"
put_secret appinsights-conn "$AI_CONN"

echo "== 7/10 Container Apps environment"
"$AZ" containerapp env show -g "$RG" -n "$ENV" -o none 2>/dev/null || \
"$AZ" containerapp env create -g "$RG" -n "$ENV" -l "$LOC" -o none

echo "== 8/10 the app: 0.25 vCPU / 0.5 GiB, exactly 1 replica (worker thread must never sleep or double)"
if ! "$AZ" containerapp show -g "$RG" -n "$APP" -o none 2>/dev/null; then
  # first run: start from Microsoft's public sample image; the real image + secrets follow once the identity has its roles
  "$AZ" containerapp create -g "$RG" -n "$APP" --environment "$ENV" --system-assigned \
    --image mcr.microsoft.com/k8se/quickstart:latest \
    --target-port 8000 --ingress external --cpu 0.25 --memory 0.5Gi --min-replicas 1 --max-replicas 1 -o none
fi
"$AZ" containerapp identity assign -g "$RG" -n "$APP" --system-assigned -o none
APP_PID=$("$AZ" containerapp show -g "$RG" -n "$APP" --query identity.principalId -o tsv)
ACR_ID=$("$AZ" acr show -g "$RG" -n "$ACR" --query id -o tsv)
"$AZ" role assignment create --assignee-object-id "$APP_PID" --assignee-principal-type ServicePrincipal \
  --role 4633458b-17de-408a-b874-0445c86b69e6 --scope "$KV_ID" -o none     # read secrets of this vault, nothing else
"$AZ" role assignment create --assignee-object-id "$APP_PID" --assignee-principal-type ServicePrincipal \
  --role 7f951dda-4ed3-4680-a7ca-43fe172d538d --scope "$ACR_ID" -o none                     # pull images from this registry, nothing else
"$AZ" containerapp registry set -g "$RG" -n "$APP" --server "$ACR.azurecr.io" --identity system -o none

echo "== 9/10 Microsoft sign-in in front of the whole app (ticket 20)"
# Source: learn.microsoft.com/azure/container-apps/authentication-entra (app registration, redirect URI
# /.auth/login/aad/callback, issuer .../v2.0) and .../authentication ("Require authentication").
# Rerun-safe: the registration is found by name; its secret is kept in .env.azure (gitignored) and Key Vault.
FQDN=$("$AZ" containerapp show -g "$RG" -n "$APP" --query properties.configuration.ingress.fqdn -o tsv)
TENANT=$("$AZ" account show --query tenantId -o tsv)
AAD_APP_ID=$("$AZ" ad app list --display-name "$APP" --query "[0].appId" -o tsv)
if [ -z "$AAD_APP_ID" ]; then
  AAD_APP_ID=$("$AZ" ad app create --display-name "$APP" --sign-in-audience AzureADMyOrg --web-redirect-uris "https://$FQDN/.auth/login/aad/callback" --enable-id-token-issuance true --query appId -o tsv)
fi
if ! grep -q "^AAD_SECRET=" "$STATE"; then
  echo "AAD_SECRET=$("$AZ" ad app credential reset --id "$AAD_APP_ID" --append --display-name containerapp-auth --years 1 --query password -o tsv)" >> "$STATE"
fi
source "$STATE"
put_secret aad-secret "$AAD_SECRET"
VAULT=https://$KV.vault.azure.net/secrets
for i in 1 2 3 4 5 6 7 8 9 10; do   # the app's new Key Vault role can take a few minutes to apply
  "$AZ" containerapp secret set -g "$RG" -n "$APP" --secrets \
    "db-url=keyvaultref:$VAULT/db-url,identityref:system" \
    "openrouter-key=keyvaultref:$VAULT/openrouter-key,identityref:system" \
    "appinsights-conn=keyvaultref:$VAULT/appinsights-conn,identityref:system" \
    "aad-secret=keyvaultref:$VAULT/aad-secret,identityref:system" -o none && break
  [ "$i" = 10 ] && { echo "app could not read Key Vault"; exit 1; }
  echo "   waiting for the app's Key Vault access ($i)"; sleep 30
done
"$AZ" containerapp auth microsoft update -g "$RG" -n "$APP" --client-id "$AAD_APP_ID" --client-secret-name aad-secret --issuer "https://login.microsoftonline.com/$TENANT/v2.0" --yes -o none
"$AZ" containerapp auth update -g "$RG" -n "$APP" --enabled true --unauthenticated-client-action RedirectToLoginPage --redirect-provider azureactivedirectory --require-https true -o none

echo "== 10/10 run the real image, every setting a Key Vault reference, then remove what ticket 17 left behind"
"$AZ" containerapp update -g "$RG" -n "$APP" --image "$ACR.azurecr.io/assa-s1:latest" --revision-suffix "r$(date +%s)" \
  --set-env-vars DATABASE_URL=secretref:db-url OPENROUTER_API_KEY=secretref:openrouter-key \
    APPLICATIONINSIGHTS_CONNECTION_STRING=secretref:appinsights-conn AI_MODE=real AUTH_MODE=azure DB_SETUP=0 -o none
# ticket 17 kept the registry password and the plain sign-in secret as app secrets; nothing uses them now
for s in $("$AZ" containerapp secret list -g "$RG" -n "$APP" --query "[].name" -o tsv | tr -d '\r'); do
  case "$s" in db-url|openrouter-key|appinsights-conn|aad-secret) ;; *) "$AZ" containerapp secret remove -g "$RG" -n "$APP" --secret-names "$s" -o none ;; esac
done
"$AZ" acr update -n "$ACR" --admin-enabled false -o none
URL=https://$FQDN
grep -q "^APP_URL=" "$STATE" || echo "APP_URL=$URL" >> "$STATE"
echo "Public URL: $URL/docs"
echo "Logs for one claim: App Insights $AI > Logs > traces | where customDimensions.run_id == \"<run id>\""
