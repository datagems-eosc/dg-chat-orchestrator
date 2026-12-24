# dg-chat-orchestrator

Chat orchestrator of the DataGEMS platform.

It answers a user's **question** from the datasets selected for it (by browsing or from
cross-dataset discovery's suggestions). It runs after `dg-intent-disambiguation` has
classified the input as a `question`, not a dataset search.

| Input (camelCase) | From |
|---|---|
| `question` | what the user typed |
| `datasetIds` | the datasets selected for this question |
| `conversationId` (optional) | the chat, for the logs; not returned |

The response is the Gateway's `InDataExplore` model, the one `in-data-explore` returns
today, so the Gateway can return it as it comes: a `markdown` entry from the agent, or,
for a question on ERA5-Land alone, in-dataset discovery's rows as a `table` entry with
its SQL (run as an Analytical Pattern through DMM, which keeps it in its AP log). `steps` says how the answer was found: the plan, each tool call with its input
and output, and the answer. Datasets that could not be used are failed entries. Failures use the DataGEMS
common error format (dg-feature-tracking#9).

> **Status: v1.1.0.** An LLM agent on SCAYLE answers from the selected
> datasets: it keeps those the caller may search, reads their profiles from DMM, plans,
> and answers with two tools, `tabular_qa` (SQL over a dataset's tables) and `text_qa`
> (passages from cross-dataset discovery). Changes per version: [CHANGELOG.md](CHANGELOG.md).

**Documentation:** <https://datagems-eosc.github.io/dg-chat-orchestrator/> (sources in
[docs/](docs/)). The [Architecture](docs/docs/architecture.md) page describes the agent
loop and the ERA5-Land route; the [Integration Guide](docs/docs/integration.md) has the API contract.

## How it will work

An **answer agent** (an LLM on SCAYLE) loops until it has an answer: it reads the
question, the dataset profiles and the passages, picks a tool, reads the result and
decides whether to call another tool or write the final answer. The tools are:

| Tool | Answers a question over | Status |
|---|---|---|
| `text_qa` | the text of one dataset: CDD is searched for exactly the question `text_qa` is asked, in that dataset, and it answers only from the passages found; a dataset with only tables is refused, pointing the agent to `tabular_qa` | prototype |
| `tabular_qa` | one or more tables of one dataset, files (CSV, TSV, Parquet, JSON) or tables of its PostgreSQL database, plus earlier results (r1, r2 …) from any dataset, joined in one read-only SQL query | prototype |

A selected dataset is used only when the caller holds `dg_ds-search` or
`dg_ds-power-search` on it, read from the Gateway with the caller's token (callers with
`dg_admin` or `dg_system` are not checked). Profiles then come from DMM
(`GET /api/v1/dataset/get/{id}`), read with the same token.

## Run locally

Needs [uv](https://docs.astral.sh/uv/) and the SCAYLE dev VPN.

```bash
make install
cp .env.example .env      # fill in SCAYLE_USERNAME / SCAYLE_PASSWORD, no quotes;
                          # ENABLE_AUTH=false there skips the token and grant checks
make run                  # http://localhost:8000/swagger
```

```bash
curl -s localhost:8000/api/v1/answer \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"question": "What was the mean temperature in Athens in 2020?",
       "datasetIds": ["<dataset id>"]}'
```

With `ENABLE_AUTH=false` the token and the dataset grants are not checked, but the
token is still forwarded to DMM and CDD, which need it. `$TOKEN` must be a dev AAI access
token with their audiences (`data-model-management-api`, `cross-dataset-discovery-api`);
the `datagems` client scope carries both.

[scripts/dmm-examples.sh](scripts/dmm-examples.sh) gets such a token and shows the common
reads against dev: dataset ids, search, one profile as PG-JSON or Croissant, files,
columns, bulk dumps, and a call to the local service. Run it without arguments for the
list; `TOKEN=$(scripts/dmm-examples.sh token)` fills the variable above.

## Tests

| Command | What it does |
|---|---|
| `make test` | Unit tests with a scripted LLM, DMM and CDD; no network needed, runs in CI |
| `make test-live` | SCAYLE: model listed, model calls a tool. DMM: reads a profile (needs `LIVE_DMM_TOKEN`, `LIVE_DATASET_ID`) |

## Configuration

All settings are environment variables; see [.env.example](.env.example) and the
[Configuration](docs/docs/configuration.md) page for the full list. Hosts have no
default: the service does not start without `DMM_BASE_URL` and `CDD_BASE_URL`, nor, with
authentication on, without `OIDC_ISSUER` and `GATEWAY_API_URL`.

| Variable | Default | Purpose |
|---|---|---|
| `BASE_URL` | empty | Path prefix behind the ingress (`/dg-chat-orchestrator`) |
| `LOG_LEVEL`, `LOG_JSON` | `INFO`, `false` | JSON logs in Kubernetes |
| `SCAYLE_BASE_URL` | `https://chat.scayle.es/api` | Dev: `https://172.16.59.5:32443/api` |
| `SCAYLE_USERNAME`, `SCAYLE_PASSWORD` | | From the Vault secret in Kubernetes |
| `SCAYLE_VERIFY_SSL` | `true` | `false` for the dev proxy |
| `SCAYLE_TIMEOUT` | `60` | Read timeout per LLM call, seconds |
| `AGENT_MODEL` | `qwen3.8-flash-next` | Model ids are case sensitive and get renamed |
| `DMM_BASE_URL` | none | In Kubernetes: `http://data-model-management-service.univr.svc.cluster.local:5000` |
| `CDD_BASE_URL` | none | In Kubernetes: `http://cross-dataset-discovery-api-service.athenarc.svc.cluster.local:8000` |
| `ERA5LAND_DATABASE` | `ds_era5_land` | Questions on ERA5-Land alone go to in-dataset discovery as an AP through DMM. Empty sends them to the agent |
| `ERA5LAND_TIMEOUT` | `180` | Seconds DMM may take for such a question |
| `DMM_VERIFY_SSL`, `DMM_TIMEOUT` | `true`, `30` | |
| `DMM_PROFILE_FORMAT` | `croissant` | Empty for the raw MoMa graph |
| `ENABLE_AUTH` | `true` | Require a DataGEMS AAI bearer token and check dataset grants; `false` for local runs only |
| `OIDC_ISSUER` | none | Token issuer; keys come from its JWKS endpoint |
| `GATEWAY_API_URL` | none | The Gateway, for the caller's dataset grants (`https://datagems-dev.scayle.es/gw`) |
| `OIDC_AUDIENCE` | `dg-chat-orchestrator` | Required `aud` value; empty skips the check |

Logs are structured (structlog). Each request carries the Gateway's
`x-tracking-correlation` header as `DGCorrelationId`, forwarded to DMM, and the caller
as `ClientId` and `UserId`, the same names the Gateway uses. Question text is logged
only at `DEBUG`.

## Endpoints

| Method | Path | |
|---|---|---|
| POST | `/api/v1/answer` | Answer a question |
| GET | `/` | Liveness |
| GET | `/monitoring/ready` | Readiness; depends on neither SCAYLE nor DMM |
| GET | `/monitoring/health-check` | Release tag and commit; SCAYLE and model availability, DMM and CDD reachability; always 200 |
| GET | `/swagger`, `/redoc`, `/openapi.json` | API docs |

## Release

The DataGEMS release process (dg-feature-tracking#7); details in
[Maintenance](docs/docs/maintenance.md#release).

1. Rename the milestone `vNext` to the version (`vX.Y.Z`), bump `version` in
   `pyproject.toml`, `chat_orchestrator/__init__.py` and `uv.lock`, and add the
   version's section to [CHANGELOG.md](CHANGELOG.md).
2. Tag `vX.Y.Z` on `main` and push the tag. GitHub Actions runs the tests, publishes
   `ghcr.io/datagems-eosc/dg-chat-orchestrator:vX.Y.Z` and the GitHub Release.
3. Set the image tag in `dg-chat-orchestrator-deployment-dev` and run its deploy script.
   Prod moves only with a platform release.
4. Run the **Deploy Docs (On-Demand)** workflow with the tag, e.g. `v1.0.0`.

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
| Build and Push Chat Orchestrator Image | `v*` tag | runs the tests, publishes the Docker image and the GitHub Release |
| Deploy Docs (On-Demand) | manual, with a version | publishes the docs site |
| CodeQL Scan (On-Demand) | manual | static analysis of Python and workflow files |
| Vulnerability Scan (On-Demand) | manual, with an image tag | Trivy scan of the Dockerfile and image |
| Code Metrics (On-Demand) | manual | radon maintainability, complexity and size report |

## Layout

```
chat_orchestrator/
  main.py            app factory, correlation id and access log middleware
  routes/            answer and health endpoints
  agent/agent.py     the answer agent: loads profiles, plans, calls tools, answers
  agent/prompts.py   what the agent tells the LLM
  agent/tools.py     the tools offered to the LLM: text_qa, tabular_qa
  steps.py           the steps shown in the response: plan, tool calls, answer
  clients/dmm.py     DMM client: dataset profiles with the caller's token
  clients/cdd.py     cross-dataset discovery's search (POST /search/) with the caller's token
  clients/headers.py the token and correlation id forwarded to DMM and CDD
  llm/scayle.py      SCAYLE client: LDAP token, renewal on 401, one retry, tool calling
  llm/text.py        reading what the LLM wrote: reasoning blocks, code blocks, JSON
  qa/text_qa.py      searches CDD for its question in one dataset, answers from what it finds
  qa/tabular/        answers over a dataset's tables: tabular_qa.py has the LLM write one
                     SQL query, executor.py checks and runs it, store.py attaches the
                     dataset's files database, its PostgreSQL database and the
                     request's results database read-only; each request's files
                     databases are deleted when its answer is done
  qa/results.py      a request's saved results (r1, r2 …) in a temporary DuckDB database,
                     used by name in later steps
  qa/models.py, exceptions.py, prompts.py, formatting.py   shared by text_qa and tabular_qa
  profiles.py        reading Croissant profiles: files, columns, summary for the LLM
  auth.py            AAI token validation (JWKS, issuer, expiry, audience, realm role)
  grants.py          which selected datasets the caller may ask about (context grants)
  clients/gateway.py the caller's dataset context grants, from the Gateway API
  schemas.py         request and response models
docs/                documentation site (MkDocs)
scripts/             OpenAPI export for the docs, release notes, DMM examples
tests/               unit tests; test_live.py needs the VPN
```
