# Deployment

The service runs on the DataGEMS Kubernetes clusters at SCAYLE, namespace `athenarc`,
under the path `/dg-chat-orchestrator`.

| | Dev | Prod |
|---|---|---|
| Repository | `dg-chat-orchestrator-deployment-dev` | `dg-chat-orchestrator-deployment-prod` |
| URL | `https://datagems-dev.scayle.es/dg-chat-orchestrator` | `https://app.datagems.eu/dg-chat-orchestrator` |
| SCAYLE | dev proxy, no TLS verification | `https://chat.scayle.es/api` |
| AAI realm | `dev` | `app` |
| DMM | in-cluster Service `data-model-management-service.univr:5000` | the same |

## Image

`ghcr.io/datagems-eosc/dg-chat-orchestrator:vX.Y.Z`, built by GitHub Actions when a `v*`
tag is pushed. The image runs as a non-root user (uid 10001) with a read-only root file
system and listens on port 8000.

## Before the First Deploy

1. **Vault**: path `athenarc/dg-chat-orchestrator` (kv-v2 mount `kvv2`) with
   `SCAYLE_USERNAME` and `SCAYLE_PASSWORD`, on each cluster's Vault.
2. **AAI**: a Keycloak client / audience `dg-chat-orchestrator`, in the `datagems` client
   scope, in the `dev` and `app` realms.
3. **Image**: push the tag `v0.1.0` in this repository.

Then run the deploy script of the deployment repository.

## Probes

| Probe | Path | Depends on |
|---|---|---|
| Liveness | `/` | nothing |
| Readiness | `/monitoring/ready` | nothing |

Neither depends on SCAYLE or DMM. `/monitoring/health-check` reports both and always
returns 200.
