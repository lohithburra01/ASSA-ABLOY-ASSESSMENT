#!/usr/bin/env bash
# Ticket 09: S3 code agent as its OWN Container App next to S1. Nothing here changes, replaces or deletes
# anything of S1: every new resource is named assa-s3-*, S1's state file .env.azure is only READ (registry
# suffix + Postgres admin password), S3's own state is .env.azure.s3 (gitignored).
# Shared with S1 (added to, never changed): resource group (keeps the budget alarm), registry (new image
# assa-s3:latest), Container Apps environment, Postgres server (new database refunds_s3 + new login s3_app).
# Own: app assa-s3-app (0 replicas when idle), Key Vault, App Insights, Entra app registration (API sign-in).
# Rerunnable. Needs: Azure CLI, `az login`, S1 deployed (infra/deploy.sh), OPENROUTER_API_KEY in .env.
# Sources: learn.microsoft.com/azure/container-apps/quickstart-code-to-cloud (acr build, containerapp create),
#   .../container-apps/scale-app (min replicas 0), .../container-apps/manage-secrets (keyvaultref),
#   .../container-apps/managed-identity-image-pull, .../container-apps/authentication (Return401 for APIs,
#   X-MS-CLIENT-PRINCIPAL-NAME), .../container-apps/authentication-entra (client id is always an allowed audience),
#   .../entra/identity-platform/quickstart-configure-app-expose-web-apis (scope + preauthorized client),
#   Microsoft Graph "application resource type" (api.oauth2PermissionScopes, preAuthorizedApplications,
#   requestedAccessTokenVersion), .../cli/azure/account#az-account-get-access-token (--scope).
set -euo pipefail
export PYTHONIOENCODING=utf-8   # Azure CLI on Windows crashes printing build logs in cp1252 (seen 2026-12-08)
export MSYS_NO_PATHCONV=1      # keep Azure ids like /subscriptions/... unchanged in Git Bash (seen 2026-12-08)
cd "$(dirname "$0")/.."
AZ="${AZ:-az}"
command -v "$AZ" >/dev/null || AZ="/c/Program Files/Microsoft SDKs/Azure/CLI2/wbin/az.cmd"

RG=assa-assessment
LOC=northeurope
[ -f .env.azure ] || { echo "S1 is not deployed here (.env.azure missing): run infra/deploy.sh first"; exit 1; }
S1_SUF=$(grep -E '^SUF=' .env.azure | head -1 | cut -d= -f2-)          # read only
S1_PG_PASS=$(grep -E '^PG_PASS=' .env.azure | head -1 | cut -d= -f2-)  # read only
STATE=.env.azure.s3
[ -f "$STATE" ] || {
  { echo "S3_SUF=$(python -c "import secrets;print(secrets.token_hex(3))")"
    echo "S3_DB_PASS=$(python -c "import secrets;print('Aa1-' + secrets.token_urlsafe(18))")"; } > "$STATE"
}
source "$STATE"
ACR=assas1acr$S1_SUF          # S1's registry: S3 adds its own image name only
ENV=assa-s1-env               # S1's environment: S3 adds its own app only
PG=assa-s1-pg-$S1_SUF         # S1's server: S3 adds its own database + login only
PG_USER=refunds               # server admin (from S1's state), used only here to create S3's tables + login
APP=assa-s3-app
KV=assa-s3-kv-$S3_SUF
LAW=assa-s3-logs
AI=assa-s3-insights
DB=refunds_s3
APP_DB_USER=s3_app
KEY=$(grep -E '^OPENROUTER_API_KEY=' .env | cut -d= -f2-)
[ -n "$KEY" ] || { echo "OPENROUTER_API_KEY missing in .env"; exit 1; }
TMP=$(cygpath -m "$(mktemp -d)")   # Windows form: az.cmd reads @file bodies itself (MSYS_NO_PATHCONV is on)
trap 'rm -rf "$TMP"' EXIT

echo "== 1/8 build the S3 image into the existing registry (new name assa-s3:latest; S1's image untouched)"
"$AZ" acr build -r "$ACR" -t assa-s3:latest -f Dockerfile.s3 . --no-logs -o none

echo "== 2/8 S3's own database + own login on the existing server (this machine's IP is let in, then removed)"
"$AZ" postgres flexible-server db show -g "$RG" --server-name "$PG" --name "$DB" -o none 2>/dev/null || \
  "$AZ" postgres flexible-server db create -g "$RG" --server-name "$PG" --name "$DB" -o none
DB_HOST="$PG.postgres.database.azure.com:5432/$DB?sslmode=require"
MYIP=$(curl -s https://api.ipify.org)
"$AZ" postgres flexible-server firewall-rule create -g "$RG" --server-name "$PG" --name s3-seed-from-laptop \
  --start-ip-address "$MYIP" --end-ip-address "$MYIP" -o none
# as admin: importing the store creates the s3_* tables; then the app's login may read/add/update rows only
DATABASE_URL="postgresql://$PG_USER:$S1_PG_PASS@$DB_HOST" APP_DB_USER="$APP_DB_USER" APP_DB_PASS="$S3_DB_PASS" \
  DB_SETUP=1 python -c "import os, app.s3agent.store; from app import db; db.grant_app_user(os.environ['APP_DB_USER'], os.environ['APP_DB_PASS']); print('s3 tables + s3_app ok')"
"$AZ" postgres flexible-server firewall-rule delete -g "$RG" --server-name "$PG" --name s3-seed-from-laptop --yes -o none

echo "== 3/8 S3's own Application Insights (own Log Analytics workspace, 30-day retention)"
"$AZ" monitor log-analytics workspace show -g "$RG" -n "$LAW" -o none 2>/dev/null || \
  "$AZ" monitor log-analytics workspace create -g "$RG" -n "$LAW" -l "$LOC" --retention-time 30 -o none
LAW_ID=$("$AZ" monitor log-analytics workspace show -g "$RG" -n "$LAW" --query id -o tsv)
"$AZ" monitor app-insights component show -g "$RG" -a "$AI" -o none 2>/dev/null || \
  "$AZ" monitor app-insights component create -g "$RG" -a "$AI" -l "$LOC" --workspace "$LAW_ID" --application-type web -o none
AI_CONN=$("$AZ" monitor app-insights component show -g "$RG" -a "$AI" --query connectionString -o tsv)

echo "== 4/8 S3's own Key Vault + its 3 secrets"
"$AZ" keyvault show -g "$RG" -n "$KV" -o none 2>/dev/null || \
  "$AZ" keyvault create -g "$RG" -n "$KV" -l "$LOC" --enable-rbac-authorization true -o none
KV_ID=$("$AZ" keyvault show -g "$RG" -n "$KV" --query id -o tsv)
ME=$("$AZ" ad signed-in-user show --query id -o tsv)
"$AZ" role assignment create --assignee-object-id "$ME" --assignee-principal-type User \
  --role b86a8fe4-44ce-4948-aee5-eccb2c155cd7 --scope "$KV_ID" -o none   # Key Vault Secrets Officer: you, to write
put_secret() {   # role assignments can take a few minutes to apply, so retry
  for i in 1 2 3 4 5 6 7 8 9 10; do
    "$AZ" keyvault secret set --vault-name "$KV" -n "$1" --value "$2" -o none 2>/dev/null && return 0
    echo "   waiting for Key Vault access ($i)"; sleep 30
  done
  echo "could not write secret $1"; exit 1
}
put_secret db-url "postgresql://$APP_DB_USER:$S3_DB_PASS@$DB_HOST"
put_secret openrouter-key "$KEY"
put_secret appinsights-conn "$AI_CONN"

echo "== 5/8 the app: 1 vCPU / 2 GiB (live runs 2026-12-09: 0.5 GiB killed for memory, exit 137; 1 GiB peaked at 877 MB), 0 replicas when idle, at most 1"
# at most 1: a run lives in one replica's memory and disk, so every poll must reach the same replica
if ! "$AZ" containerapp show -g "$RG" -n "$APP" -o none 2>/dev/null; then
  "$AZ" containerapp create -g "$RG" -n "$APP" --environment "$ENV" --system-assigned \
    --image mcr.microsoft.com/k8se/quickstart:latest \
    --target-port 8000 --ingress external --cpu 1 --memory 2Gi --min-replicas 0 --max-replicas 1 -o none
fi
APP_PID=$("$AZ" containerapp show -g "$RG" -n "$APP" --query identity.principalId -o tsv)
ACR_ID=$("$AZ" acr show -g "$RG" -n "$ACR" --query id -o tsv)
"$AZ" role assignment create --assignee-object-id "$APP_PID" --assignee-principal-type ServicePrincipal \
  --role 4633458b-17de-408a-b874-0445c86b69e6 --scope "$KV_ID" -o none    # Key Vault Secrets User: S3's vault only
"$AZ" role assignment create --assignee-object-id "$APP_PID" --assignee-principal-type ServicePrincipal \
  --role 7f951dda-4ed3-4680-a7ca-43fe172d538d --scope "$ACR_ID" -o none   # AcrPull: pull images, nothing else
"$AZ" containerapp registry set -g "$RG" -n "$APP" --server "$ACR.azurecr.io" --identity system -o none

echo "== 6/8 Entra app registration for the S3 API (the CLI asks Azure CLI for a token to it; no browser, no secret)"
TENANT=$("$AZ" account show --query tenantId -o tsv)
AAD_APP_ID=$("$AZ" ad app list --display-name "$APP" --query "[0].appId" -o tsv)
[ -n "$AAD_APP_ID" ] || AAD_APP_ID=$("$AZ" ad app create --display-name "$APP" --sign-in-audience AzureADMyOrg --query appId -o tsv)
"$AZ" ad sp show --id "$AAD_APP_ID" -o none 2>/dev/null || "$AZ" ad sp create --id "$AAD_APP_ID" -o none
OBJ=$("$AZ" ad app show --id "$AAD_APP_ID" --query id -o tsv)
SCOPE_ID=$("$AZ" ad app show --id "$AAD_APP_ID" --query "api.oauth2PermissionScopes[0].id" -o tsv)
if [ -z "$SCOPE_ID" ]; then
  SCOPE_ID=$(python -c "import uuid;print(uuid.uuid4())")
  # v2 tokens: aud = the app's client id (always allowed) and issuer .../v2.0 (matches step 7)
  cat > "$TMP/scope.json" <<EOF
{"identifierUris": ["api://$AAD_APP_ID"],
 "api": {"requestedAccessTokenVersion": 2, "oauth2PermissionScopes": [{"id": "$SCOPE_ID", "value": "user_impersonation",
   "type": "User", "isEnabled": true, "adminConsentDisplayName": "Use the S3 code agent",
   "adminConsentDescription": "Lets the signed-in user call the S3 code agent API.",
   "userConsentDisplayName": "Use the S3 code agent", "userConsentDescription": "Call the S3 code agent API as you."}]}}
EOF
  "$AZ" rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/$OBJ" --headers Content-Type=application/json --body "@$TMP/scope.json" -o none
fi
# Azure CLI's public client id (04b07795-...) may get tokens for this scope without a consent prompt
cat > "$TMP/preauth.json" <<EOF
{"api": {"preAuthorizedApplications": [{"appId": "04b07795-8ddb-461a-bbee-02f9e1bf7b46", "delegatedPermissionIds": ["$SCOPE_ID"]}]}}
EOF
"$AZ" rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/$OBJ" --headers Content-Type=application/json --body "@$TMP/preauth.json" -o none

echo "== 7/8 secrets as Key Vault references + sign-in in front of every route (no token -> 401)"
VAULT=https://$KV.vault.azure.net/secrets
for i in 1 2 3 4 5 6 7 8 9 10; do   # the app's new Key Vault role can take a few minutes to apply
  "$AZ" containerapp secret set -g "$RG" -n "$APP" --secrets \
    "db-url=keyvaultref:$VAULT/db-url,identityref:system" \
    "openrouter-key=keyvaultref:$VAULT/openrouter-key,identityref:system" \
    "appinsights-conn=keyvaultref:$VAULT/appinsights-conn,identityref:system" -o none && break
  [ "$i" = 10 ] && { echo "app could not read Key Vault"; exit 1; }
  echo "   waiting for the app's Key Vault access ($i)"; sleep 30
done
"$AZ" containerapp auth microsoft update -g "$RG" -n "$APP" --client-id "$AAD_APP_ID" \
  --issuer "https://login.microsoftonline.com/$TENANT/v2.0" --allowed-token-audiences "api://$AAD_APP_ID" --yes -o none
"$AZ" containerapp auth update -g "$RG" -n "$APP" --enabled true --unauthenticated-client-action Return401 --require-https true -o none

echo "== 8/8 run the S3 image, every secret a Key Vault reference"
"$AZ" containerapp update -g "$RG" -n "$APP" --image "$ACR.azurecr.io/assa-s3:latest" --revision-suffix "r$(date +%s)" --cpu 1 --memory 2Gi \
  --set-env-vars DATABASE_URL=secretref:db-url OPENROUTER_API_KEY=secretref:openrouter-key \
    APPLICATIONINSIGHTS_CONNECTION_STRING=secretref:appinsights-conn AI_MODE=real AUTH_MODE=azure DB_SETUP=0 -o none
FQDN=$("$AZ" containerapp show -g "$RG" -n "$APP" --query properties.configuration.ingress.fqdn -o tsv)
grep -v -E '^(S3_BASE_URL|S3_SCOPE)=' "$STATE" > "$TMP/state" || true
{ cat "$TMP/state"; echo "S3_BASE_URL=https://$FQDN"; echo "S3_SCOPE=api://$AAD_APP_ID/user_impersonation"; } > "$STATE"
echo "Use it:  S3_BASE_URL=https://$FQDN S3_SCOPE=api://$AAD_APP_ID/user_impersonation python -m s3 @s3/demo_request.md"
echo "Logs for one run: App Insights $AI > Logs > traces | where customDimensions.run_id == \"<run id>\""
