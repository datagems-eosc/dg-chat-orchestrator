# dg-chat-orchestrator

Chat orchestrator of the DataGEMS platform.

It answers a user's **question** from the datasets that cross-dataset discovery (CDD)
found. It runs after `dg-intent-disambiguation` has classified the input as a
`question`, not a dataset search. The reply is Markdown.

| Input | From |
|---|---|
| `question` | what the user typed |
| `dataset_ids` | the datasets CDD found for it |
| `chunks` (optional) | the passages CDD found, with their text |

> **Status: scaffold.** The API, auth, SCAYLE access, DMM access, tests, CI, docs and
> deployments are in place. Dataset profiles are read from DMM for real; the answer
> itself is a **mock**. The answer agent is the next step.

**Documentation:** <https://datagems-eosc.github.io/dg-chat-orchestrator/> (sources in
[docs/](docs/)). The [Architecture](docs/docs/architecture.md) page describes the planned
agent loop; the [Integration Guide](docs/docs/integration.md) has the API contract.

## How it will work

An **answer agent** (an LLM on SCAYLE) loops until it has an answer: it reads the
question, the dataset profiles and the passages, picks a tool, reads the result and
decides whether to call another tool or write the final answer. The tools are:

| Tool | Answers a question over | Status |
|---|---|---|
| `chunk_qa` | the passages CDD returned | interface only |
| `tabular_qa` | one CSV or Excel file of a dataset | interface only |

Profiles come from DMM (`GET /api/v1/dataset/get/{id}`), read with the **caller's
token**, so the agent only sees datasets the user may see.

## Run locally

Needs [uv](https://docs.astral.sh/uv/) and the SCAYLE dev VPN.

```bash
make install
cp .env.example .env      # fill in SCAYLE_USERNAME / SCAYLE_PASSWORD, no quotes
make run                  # http://localhost:8000/swagger
```

```bash
curl -s localhost:8000/api/v1/answer \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"question": "What was the mean temperature in Athens in 2020?",
       "dataset_ids": ["<dataset id>"]}'
```

With `ENABLE_AUTH=false` the token is not checked, but it is still forwarded to DMM,
which needs it. `$TOKEN` must be a dev AAI access token with DMM's audience
(`data-model-management-api`).

## Tests

| Command | What it does |
|---|---|
| `make test` | Unit tests with a fake LLM and a fake DMM; no network needed, runs in CI |
| `make test-live` | SCAYLE: model listed, model calls a tool. DMM: reads a profile (needs `LIVE_DMM_TOKEN`, `LIVE_DATASET_ID`) |

## Configuration

All settings are environment variables; see [.env.example](.env.example).

| Variable | Default | Purpose |
|---|---|---|
| `BASE_URL` | empty | Path prefix behind the ingress (`/dg-chat-orchestrator`) |
| `LOG_LEVEL`, `LOG_JSON` | `INFO`, `false` | JSON logs in Kubernetes |
| `ANSWER_MODE` | `mock` | Only `mock` exists for now |
| `SCAYLE_BASE_URL` | `https://chat.scayle.es/api` | Dev: `https://172.16.59.5:32443/api` |
| `SCAYLE_USERNAME`, `SCAYLE_PASSWORD` | | From the Vault secret in Kubernetes |
| `SCAYLE_VERIFY_SSL` | `true` | `false` for the dev proxy |
| `SCAYLE_TIMEOUT` | `60` | Read timeout per LLM call, seconds |
| `AGENT_MODEL` | `qwen3.8-flash-next` | Model ids are case sensitive and get renamed |
| `DMM_BASE_URL` | dev public URL | In Kubernetes: `http://data-model-management-service.univr.svc.cluster.local:5000` |
| `DMM_VERIFY_SSL`, `DMM_TIMEOUT` | `true`, `30` | |
| `DMM_PROFILE_FORMAT` | `croissant` | Empty for the raw MoMa graph |
| `ENABLE_AUTH` | `false` | Require a DataGEMS AAI bearer token |
| `OIDC_ISSUER` | dev realm | Token issuer; keys come from its JWKS endpoint |
| `OIDC_AUDIENCE` | `dg-chat-orchestrator` | Required `aud` value; empty skips the check |

Logs are structured (structlog). Each request carries the Gateway's
`x-tracking-correlation` header as `DGCorrelationId`, forwarded to DMM, and the caller
as `ClientId` and `UserId`, the same names the Gateway uses. Question text is logged
only at `DEBUG`.

## Endpoints

| Method | Path | |
|---|---|---|
| POST | `/api/v1/answer` | Answer a question (mock for now) |
| GET | `/` | Liveness |
| GET | `/monitoring/ready` | Readiness; depends on neither SCAYLE nor DMM |
| GET | `/monitoring/health-check` | SCAYLE and model availability, DMM reachability; always 200 |
| GET | `/swagger`, `/redoc`, `/openapi.json` | API docs |

## Release

1. Bump `version` in `pyproject.toml` and `chat_orchestrator/__init__.py`.
2. Tag `vX.Y.Z` and push the tag. GitHub Actions publishes
   `ghcr.io/datagems-eosc/dg-chat-orchestrator:vX.Y.Z`.
3. Update the image tag in `dg-chat-orchestrator-deployment-dev` (then `-prod`) and run
   its deploy script.
4. Run the **Deploy Docs (On-Demand)** workflow with the version, e.g. `0.1.0`.

## Documentation

```bash
make docs           # serve locally at http://127.0.0.1:8000
make docs-test      # strict build, fails on broken links or warnings
make docs-openapi   # refresh docs/docs/content/openapi.json after changing the API
```

`tests/test_openapi_doc.py` fails when the published OpenAPI document no longer matches
the code.

## GitHub Actions

| Workflow | Trigger | |
|---|---|---|
| Tests | push to `main`, pull requests | lint and unit tests |
| Build and Push Chat Orchestrator Image | `v*` tag | publishes the Docker image |
| Deploy Docs (On-Demand) | manual, with a version | publishes the docs site |
| CodeQL Scan (On-Demand) | manual | static analysis of Python and workflow files |
| Vulnerability Scan (On-Demand) | manual, with an image tag | Trivy scan of the Dockerfile and image |
| Code Metrics (On-Demand) | manual | radon maintainability, complexity and size report |

## Layout

```
chat_orchestrator/
  main.py            app factory, correlation id and access log middleware
  routes/            answer and health endpoints
  agent/agent.py     the answer agent (mock: loads profiles, canned answer)
  agent/tools.py     tool interfaces: chunk_qa, tabular_qa
  clients/dmm.py     DMM client: dataset profiles with the caller's token
  llm/scayle.py      SCAYLE client: LDAP token, renewal on 401, one retry, tool calling
  auth.py            AAI token validation (JWKS, issuer, expiry, audience, realm role)
  schemas.py         request and response models
docs/                documentation site (MkDocs)
scripts/             OpenAPI export for the docs
tests/               unit tests; test_live.py needs the VPN
```
