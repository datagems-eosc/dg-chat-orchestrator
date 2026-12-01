# Configuration

All settings are environment variables. Locally they come from `.env` (copy
`.env.example`); in Kubernetes from the ConfigMap `dg-chat-orchestrator-api-config` and,
for the SCAYLE credentials, the Secret `dg-chat-orchestrator-app-secrets`.

| Variable | Default | Purpose |
|---|---|---|
| `BASE_URL` | empty | Path prefix behind the ingress: `/dg-chat-orchestrator` |
| `LOG_LEVEL` | `INFO` | `DEBUG` also logs the question text |
| `LOG_JSON` | `false` | `true` in Kubernetes |
| `ANSWER_MODE` | `mock` | How answers are produced; only `mock` exists. Any other value stops the service at start-up |
| `SCAYLE_BASE_URL` | `https://chat.scayle.es/api` | Dev: the proxy `https://172.16.59.5:32443/api` |
| `SCAYLE_USERNAME`, `SCAYLE_PASSWORD` | | SCAYLE (LDAP) credentials |
| `SCAYLE_VERIFY_SSL` | `true` | `false` for the dev proxy's self-signed certificate |
| `SCAYLE_TIMEOUT` | `60` | Read timeout per LLM call, seconds |
| `AGENT_MODEL` | `qwen3.8-flash-next` | Model of the answer agent; case sensitive |
| `DMM_BASE_URL` | `https://datagems-dev.scayle.es/dmm` | In Kubernetes: `http://data-model-management-service.univr.svc.cluster.local:5000` |
| `DMM_VERIFY_SSL` | `true` | |
| `DMM_TIMEOUT` | `30` | Per DMM call, seconds |
| `DMM_PROFILE_FORMAT` | `croissant` | Empty for the raw MoMa graph (nodes and edges) |
| `ENABLE_AUTH` | `false` | `true` in every deployment |
| `OIDC_ISSUER` | dev realm | `https://app.datagems.eu/oauth/realms/app` in prod |
| `OIDC_AUDIENCE` | `dg-chat-orchestrator` | Empty skips the audience check |
| `OIDC_VERIFY_SSL` | `true` | |

`make test-live` also reads `LIVE_DMM_TOKEN` and `LIVE_DATASET_ID`.
