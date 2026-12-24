# Configuration

All settings are environment variables. Locally they come from `.env` (copy
`.env.example`); in Kubernetes from the ConfigMap `dg-chat-orchestrator-api-config` and,
for the secrets, the Secret `dg-chat-orchestrator-app-secrets` (see
[Security](security.md#secrets)).

Hosts have no default: they differ per environment. The service does not start without
`DMM_BASE_URL` and `CDD_BASE_URL`, nor, with authentication on, without `OIDC_ISSUER` and
`GATEWAY_API_URL`.

## Service

| Variable | Default | Purpose |
|---|---|---|
| `BASE_URL` | empty | Path prefix behind the ingress: `/dg-chat-orchestrator` |
| `LOG_LEVEL` | `INFO` | `DEBUG` also logs the question text |
| `LOG_JSON` | `false` | `true` in Kubernetes |

## Authentication and Grants

| Variable | Default | Purpose |
|---|---|---|
| `ENABLE_AUTH` | `true` | `false` for local runs only: no token or grant check |
| `OIDC_ISSUER` | none | The AAI realm: `https://datagems-dev.scayle.es/oauth/realms/dev`, `https://app.datagems.eu/oauth/realms/app` |
| `OIDC_AUDIENCE` | `dg-chat-orchestrator` | Required `aud` value; empty skips the audience check |
| `OIDC_VERIFY_SSL` | `true` | |
| `GATEWAY_API_URL` | none | The Gateway API, for the caller's dataset grants: `https://datagems-dev.scayle.es/gw`, `https://app.datagems.eu/gw` |
| `GATEWAY_VERIFY_SSL`, `GATEWAY_TIMEOUT` | `true`, `15` | |

## Language Model (SCAYLE)

| Variable | Default | Purpose |
|---|---|---|
| `SCAYLE_BASE_URL` | `https://chat.scayle.es/api` | Locally through the VPN: `https://172.16.59.5:32443/api` |
| `SCAYLE_USERNAME`, `SCAYLE_PASSWORD` | | SCAYLE (LDAP) credentials, from Vault |
| `SCAYLE_VERIFY_SSL` | `true` | `false` for the proxy's self-signed certificate |
| `SCAYLE_TIMEOUT` | `60` | Read timeout per LLM call, seconds |
| `AGENT_MODEL` | `qwen3.8-flash-next` | Model of the answer agent; case sensitive |
| `AGENT_MAX_STEPS` | `8` | Tool rounds per question |
| `AGENT_TIME_BUDGET` | `180` | Seconds per question; past it, `504 ANSWER_TIMEOUT` |
| `AGENT_MAX_TOKENS` | `4096` | Tokens per LLM call |
| `TABULAR_QA_THINKING` | `false` | `true` lets the model reason before writing SQL (slower) |

## Data

| Variable | Default | Purpose |
|---|---|---|
| `DMM_BASE_URL` | none | DMM: `http://data-model-management-service.univr.svc.cluster.local:5000` in Kubernetes |
| `DMM_VERIFY_SSL`, `DMM_TIMEOUT` | `true`, `30` | |
| `DMM_PROFILE_FORMAT` | `croissant` | Empty for the raw MoMa graph (nodes and edges) |
| `CDD_BASE_URL` | none | Cross-dataset discovery: `http://cross-dataset-discovery-api-service.athenarc.svc.cluster.local:8000` in Kubernetes |
| `CDD_VERIFY_SSL`, `CDD_TIMEOUT` | `true`, `30` | |
| `CDD_SEARCH_MODE` | `sparse` | `sparse` (BM25), `dense` or `hybrid` |
| `CDD_TOP_K` | `10` | Passages per search, 1 to 100 |
| `DATA_ROOT` | `/s3` | Where the dataset storage is mounted: `s3://dataset/<id>/x.csv` is read from `<DATA_ROOT>/dataset/<id>/x.csv` |
| `TABLE_WORK_DIR` | a folder in the temp dir | Per-request DuckDB databases, deleted when the answer is done |
| `MAX_TABLE_FILE_MB` | `300` | Larger table files are not loaded |
| `DATABASE_USER`, `DATABASE_PASSWORD` | empty | Read-only user of the dataset databases (`dg:DatabaseConnection`); without them those datasets fail with a clear message |
| `DUCKDB_EXTENSION_DIR` | set in the image | Where DuckDB finds its postgres extension |

## ERA5-Land

When the only dataset of a question is ERA5-Land, the question goes to in-dataset
discovery's weather agent (`GET /explore`) instead of the agent. See
[Architecture](architecture.md#era5-land-questions).

| Variable | Default | Purpose |
|---|---|---|
| `IDD_BASE_URL` | empty | In-dataset discovery: `http://in-dataset-discovery.zhaw.svc.cluster.local:8080` in Kubernetes. Empty: ERA5-Land questions go to the agent too |
| `IDD_VERIFY_SSL`, `IDD_TIMEOUT` | `true`, `180` | IDD's weather agent takes 25 to 50 s per question on dev |
| `ERA5LAND_DATABASE` | `ds_era5_land` | The database a dataset's profile must name to count as ERA5-Land. IDD's `DB_NAME_ERA5LAND` |

`make test-live` also reads `LIVE_DMM_TOKEN` and `LIVE_DATASET_ID`.
