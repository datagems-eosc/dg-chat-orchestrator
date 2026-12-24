# Integration Guide

This page is for the teams that connect the chat orchestrator to the platform: the
Gateway API (`dg-app-api`), the UI (`dg-app-ui`) and the AAI administrators. It describes
the flow, the service's API contract, and what each side needs to add. The Gateway steps
follow the existing integration of `dg-intent-disambiguation`, which is the closest
template. Names marked *suggested* are the owning team's choice.

!!! warning "Prototype"

    An LLM agent answers. The contract, authentication and dataset access are in
    place, so the integration can be built and tested now. The response shape follows
    the Gateway's `InDataExplore` model, which `in-data-explore` returns today.

## The Flow

The service handles the `question` branch of the chat, once the user has selected the
datasets (by browsing or from cross-dataset discovery's suggestions):

```mermaid
sequenceDiagram
    participant UI
    participant GW as Gateway
    participant ID as Intent disambiguation
    participant CDD as Cross-dataset discovery
    participant CO as Chat orchestrator
    participant DMM
    UI->>GW: POST /api/search/disambiguate-intent
    GW->>ID: POST /api/v1/intent
    ID-->>GW: intent = question, search_query
    GW-->>UI: intent
    UI->>GW: POST /api/search/cross-dataset (search_query)
    GW->>CDD: search
    CDD-->>GW: suggested datasets
    GW-->>UI: suggested datasets; the user selects some
    UI->>GW: POST answer endpoint (question, datasetIds)
    GW->>CO: POST /api/v1/answer (exchanged token)
    CO->>DMM: GET /api/v1/dataset/get/{id} (same token)
    DMM-->>CO: profiles the user may see
    CO->>CDD: POST /search/ per text step (same token)
    CO-->>GW: InDataExplore, or a common-format error
    GW-->>UI: InDataExplore, as it came
```

Today the last step is `POST /api/search/in-data-explore`, which calls in-dataset
discovery's `explore` and turns its answer into `InDataExplore`. The chat orchestrator
replaces that call for questions, and answers in `InDataExplore` itself, so the
Gateway's new endpoint is a copy of `in-data-explore` that returns the service's
answer as it comes. The steps before it stay as they are.

Note that `in-data-explore` sends in-dataset discovery only the question: `/explore`
always queries the ERA5-Land database, whatever datasets are selected, and checks no
dataset grants. This service checks the grants and sends ERA5-Land questions there only
when ERA5-Land is the only dataset, as an Analytical Pattern through DMM, which keeps
it in its AP log.

## The Service's API

| | Dev | Prod |
|---|---|---|
| In-cluster base URL (for the Gateway) | `http://dg-chat-orchestrator-api-service.athenarc.svc.cluster.local:8000/` | the same |
| Public base URL (for testing, dev needs the VPN) | `https://datagems-dev.scayle.es/dg-chat-orchestrator/` | `https://app.datagems.eu/dg-chat-orchestrator/` |
| Endpoint | `POST api/v1/answer` | |
| Swagger | `{public base}/swagger` | |

### Request

```http
POST /api/v1/answer
Authorization: Bearer <exchanged token>
x-tracking-correlation: <correlation id>
Content-Type: application/json
```

```json
{
  "conversationId": "7d0c4f6e-2b1a-4c9e-9f3d-5a8e1c2b7d40",
  "question": "What was the average temperature in Athens each month in summer 2024?",
  "datasetIds": ["9b25bc46-8bd3-4f7f-94b4-52dbc38c130f"]
}
```

| Field | Required | Limits | Notes |
|---|---|---|---|
| `conversationId` | no | UUID | For the logs; not returned |
| `question` | yes | 1 to 4000 characters | The user's text as typed, not intent disambiguation's `search_query` |
| `datasetIds` | yes | 1 to 20 UUIDs | The datasets selected for this question, sent with every question; duplicates are dropped |

The request carries no passages: `text_qa` searches cross-dataset discovery itself, for
the question each step must answer.

### Response

The Gateway's `InDataExplore` model (`question`, `data`, `status`, `statusName`,
`entries`). An agent answer is a `markdown` entry (`result.kind` 2); an ERA5-Land answer
is a `table` entry (`result.kind` 1) with its SQL in `process.sql.query`, built as the
Gateway's `InDataExplorationBuilder` builds it. A dataset that cannot be used is a failed
entry (`status` 1) with a `message`; it is not a failure. Fields and examples:
[API Overview](api-overview.md). Clients must ignore fields and kinds they do not know.

`steps` says how the answer was found (the plan, each tool call, the answer). The
Gateway's model does not have it yet: until it is added, the steps do not reach the UI.

### Errors

Every 4XX and 5XX response uses the common error format (dg-feature-tracking#9), with
`source: dg-chat-orchestrator` and the errors of DMM, cross-dataset discovery or the
language model in `causes`. Codes: [Status & Error Codes](error-codes.md).

| Status | When | Gateway handling |
|---|---|---|
| 200 | An answer was produced; some entries may have failed | Return it as `result`, as `in-data-explore` does |
| 401 | Token missing, expired, wrong issuer, or without the `dg-chat-orchestrator` audience | A configuration problem (AAI scope); forward as an underpinning failure |
| 403 | Token without `dg_user` or a privileged realm role (`FORBIDDEN`), or no search grant on any selected dataset (`NO_DATASET_ALLOWED`) | `NO_DATASET_ALLOWED` should not happen behind the Gateway's own dataset check; forward it (`visibility: user`) |
| 422 | Invalid body | Validate in the Gateway's lookup validator first |
| 424 | The dataset grants could not be read from the Gateway, none of the datasets could be read, the language model could not be used, or DMM or in-dataset discovery failed on an ERA5-Land question (`IDD_ERROR`) | Forward the error, with its causes |
| 503 | The AAI's signing keys could not be fetched | Underpinning failure; retrying later may succeed |
| 504 | The answer, the language model, or DMM and in-dataset discovery took too long. Answers take 5 to 50 s on dev, at most 180 s, so the Gateway's timeout for this call should be above 180 s | Forward the error |

## Authentication and Dataset Access

1. The Gateway exchanges the user's token with scope `datagems`, as it does for intent
   disambiguation (`service-intent-disambiguation.json`).
2. The service checks the token: signature, issuer, expiry, audience
   `dg-chat-orchestrator`, and a realm role (`dg_user`, or `dg_admin`, `dg_system`,
   `dg_dataset-curator`). See [Security](security.md).
3. It then reads the user's context grants on the selected datasets from the Gateway
   (`GET /api/principal/me/context-grants/dataset`, with **the same token**) and keeps
   the datasets the user holds `dg_ds-search` or `dg_ds-power-search` on. The others are
   reported as failed entries with `error.code` `DATASET_NOT_ALLOWED`. Callers with `dg_admin` or
   `dg_system` are not checked.
4. The service forwards **the same token** to DMM to read each dataset's profile. DMM
   requires the audience `data-model-management-api` and passes the token on to MoMa,
   which applies the user's dataset permissions.

5. The service also forwards **the same token** to cross-dataset discovery: `text_qa`
   searches it (`POST /search/`) for the exact question it must answer, in one dataset,
   with earlier results written in (what an encyclopaedia says about the city a table
   step found). CDD requires the audience `cross-dataset-discovery-api` and the role
   `dg_user`, and searches only datasets the user may search.

6. When the only dataset left is ERA5-Land, the service sends DMM an Analytical Pattern
   with **the same token** (`POST /api/v1/in-dataset-discovery/explore`) instead of
   running the agent. DMM forwards it to in-dataset discovery's `explore4ap`, which
   requires the audience `in-dataset-discovery` and a realm role (`dg_user`, `dg_admin`
   or `dg_system`), and checks the dataset grant again. See
   [Architecture](architecture.md#era5-land-questions).

So the exchanged token must carry `dg-chat-orchestrator`, `data-model-management-api`,
`cross-dataset-discovery-api` and, for ERA5-Land questions, `in-dataset-discovery`. Adding a `dg-chat-orchestrator` client to the
`datagems` client scope in both realms (`dev`, `app`) adds the first one. The scope
already carries the other two: a dev token with scope `datagems` (checked 2026-12-22)
has `data-model-management-api`, `cross-dataset-discovery-api` and `dg-app-api`, which the
grant query needs. It also has `in-dataset-discovery` (checked 2026-12-24).

## Gateway Changes (dg-app-api)

A new endpoint that is a copy of `SearchController.SimpleExploreAsync`
(`POST /api/search/in-data-explore`), calling this service instead of in-dataset
discovery. The response needs no builder: it is already `InDataExplore`.

| # | What | Template |
|---|---|---|
| 1 | Configuration file `service-chat-orchestrator.json` *(suggested)*, see below | `Configuration/service-in-data-exploration.json` |
| 2 | Load it in `Program.cs` and register the service in `Startup.cs` | the in-data exploration lines |
| 3 | `ChatOrchestratorHttpService` *(suggested)*: token exchange (scope `datagems`), `POST api/v1/answer` with `{question, datasetIds}`, correlation header, error mapping | `InDataExplorationHttpService.ExploreAsync` |
| 4 | Deserialize the body into `App.Model.InDataExplore` as it is (apply the request's `project` fields if wanted) | instead of `InDataExplorationResponse` and `InDataExplorationBuilder` |
| 5 | **Add a Markdown result subtype** to `InDataExplore.cs`: `InDataExploreResultKind.Markdown = 2`, `InDataExploreResultMarkdownEntry` with `Markdown`, and its `SubTypeConverterMap`. The UI already reads it (`readAnswer.ts`, kind 2) | `InDataExploreResultTableEntry` |
| 6 | Endpoint, e.g. `POST /api/search/answer` *(suggested)*, with the same lookup (`query`, `datasetIds`, `conversationOptions`, `project`), validator and censor | `SimpleExploreAsync`, `InDataExplorationLookup` |
| 7 | Conversation entries: reuse the in-data explore query and response entries, or copy them | `InDataExploreQueryConversationEntry`, `InDataSimpleExploreResponseConversationEntry` |
| 8 | A permission and an accounting resource | `KnownResources.InDataExploration` |
| 9 | `UnderpinningServiceType` value and its name `dg-chat-orchestrator` in `ErrorHandlingMiddleware`; forward its common-format errors in `causes` | `UnderpinningServiceType.InDataExploration` |
| 10 | `ChatOrchestratorBaseUrl` *(suggested)* in the dev and prod ConfigMaps | `InDataExplorationBaseUrl` in `dg-app-api-deployment-*` |

Configuration, following the intent disambiguation file:

```json
{
  "ChatOrchestratorService": {
    "Scope": "datagems",
    "BaseUrl": "%{ChatOrchestratorBaseUrl}%",
    "AnswerEndpoint": "api/v1/answer"
  }
}
```

and in both `dg-app-api.configMap.yaml` files:

```json
"ChatOrchestratorBaseUrl": "http://dg-chat-orchestrator-api-service.athenarc.svc.cluster.local:8000/"
```

**Timeouts.** The Gateway's `HttpClient:Timeout` is 600 s (`http-client.json`), and the
service's ingress allows 300 s. Answers take several LLM calls (6 to 25 s in the
mock-data runs), and stop with `ANSWER_TIMEOUT` after
`AGENT_TIME_BUDGET` (180 s by default).

## UI Changes (dg-app-ui)

Tracked in dg-app-ui#421. The response reaches the UI in the shape `in-data-explore`
returns, so `parseSearchInDataExploreResponse` and `readAnswer` read it as they are:
tables with their SQL (kind 1), Markdown answers (kind 2) and the map coordinates
(`data.InputParams`).

- **Every question** (intent `question`): call the new Gateway endpoint with the same
  payload as `searchInDataExplore`, in `src/hooks/useApi.ts` and
  `src/components/Chat/Chat.tsx`.
- **Markdown entries** (`result.kind` 2): render `result.markdown` with Chat's Markdown
  component; raw HTML is not rendered.
- **Failed entries** (`status` 1) are skipped by `readAnswer` today (`hasMissingPart`).
  Show their `result.message` as a short note under the answer. When no entry
  succeeded (`status` 1), show that message, never an empty bubble.
- **`steps`** can be ignored for now (it does not reach the UI until the Gateway's model
  has it).
- **Errors:** the common error format, as Chat already handles it (#411).

Dataset search (intent `dataset_search`) is unchanged.

## AAI (Keycloak)

- A client `dg-chat-orchestrator` in realms `dev` and `app`, added to the `datagems`
  client scope, so exchanged tokens carry its audience.
- Check that the same exchanged token also carries `data-model-management-api`.

## Trying It Without the Gateway

On dev (VPN), with a dev access token that carries both audiences:

```bash
BASE=https://datagems-dev.scayle.es/dg-chat-orchestrator

curl -s $BASE/monitoring/health-check

curl -s $BASE/api/v1/answer \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"question": "What was the mean temperature in Athens in 2020?",
       "datasetIds": ["<dataset id>"]}'
```

A dataset id the token's user may not search comes back as a failed entry with
`error.code` `DATASET_NOT_ALLOWED`; the other datasets still answer.

## Checklist

| Owner | Item |
|---|---|
| ATHENA RC | Deploy `v0.1.0` on dev (Vault path `athenarc/dg-chat-orchestrator` with the SCAYLE credentials); later prod |
| AAI administrators | `dg-chat-orchestrator` client in the `datagems` scope, `dev` and `app` realms |
| Gateway (CITE) | Steps 1 to 10 above |
| Gateway (CITE) | The Markdown result subtype (kind 2) and the `steps` field in `InDataExplore` |
| UI | Call the new endpoint for every question, with the `in-data-explore` payload (dg-app-ui#421) |
| ATHENA RC | Deploy the new image to dev once DMM and CDD access are checked (S3 mount, `/tmp` volume, memory) |

## Open Questions

1. **Who calls the service:** the Gateway directly (dg-app-ui#421), or DMM as an
   operator of an AP template (dg-feature-tracking#4)? In the second case the outputs and
   errors follow the operator specification (O3, O4).
2. **CDD in the answering flow:** dg-feature-tracking#4 says CDD is not called per
   sub-question; `text_qa` searches it for each text step.
3. **Table outputs:** return the `tabular_qa` results as `table` entries, beside the
   Markdown answer; with `sql` only when DMM can run it as is.
4. **Follow-ups**: should a follow-up carry the earlier turns (questions and answers)?
   The request has no field for them yet.
5. **CDD's audience**: does the token exchanged with scope `datagems` carry
   `cross-dataset-discovery-api`, so that the service can search CDD with it?
6. **In-dataset discovery**: does `in-data-explore` stay for the cases it already handles,
   or does the chat orchestrator replace it for all questions? For now the service
   sends ERA5-Land-only questions to IDD's weather agent itself, as an Analytical
   Pattern through DMM (`POST /api/v1/in-dataset-discovery/explore`).
