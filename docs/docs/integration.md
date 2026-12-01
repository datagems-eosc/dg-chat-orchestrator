# Integration Guide

This page is for the teams that connect the chat orchestrator to the platform: the
Gateway API (`dg-app-api`), the UI (`dg-app-ui`) and the AAI administrators. It describes
the flow, the service's API contract, and what each side needs to add. The Gateway steps
follow the existing integration of `dg-intent-disambiguation`, which is the closest
template. Names marked *suggested* are the owning team's choice.

!!! warning "The service answers with mocks for now"

    Answers have `mode: "mock"`. The contract, authentication and dataset access are
    real, so the integration can be built and tested now; only the answer text changes
    when the agent is ready.

## The Flow

The service handles the `question` branch of the chat, after intent disambiguation and
cross-dataset discovery:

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
    CDD-->>GW: datasets + hits (content, objectId, similarity)
    GW-->>UI: datasets + hits
    UI->>GW: POST answer endpoint (question, datasetIds, hits)
    GW->>CO: POST /api/v1/answer (exchanged token)
    CO->>DMM: GET /api/v1/dataset/get/{id} (same token)
    DMM-->>CO: profiles the user may see
    CO-->>GW: Markdown answer, sources, steps
    GW-->>UI: answer (and conversation entries)
```

Today the last step is `POST /api/search/in-data-explore`, which calls in-dataset
discovery's `explore`. The chat orchestrator replaces that call for questions; the first
two steps stay as they are.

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
  "question": "Which teaching methods does the course recommend?",
  "dataset_ids": ["9b25bc46-8bd3-4f7f-94b4-52dbc38c130f"],
  "chunks": [
    {
      "content": "Students work in pairs on worked examples...",
      "dataset_id": "9b25bc46-8bd3-4f7f-94b4-52dbc38c130f",
      "object_id": "38d53b0e-c88f-4509-aeea-f9cfa189eab2",
      "similarity": 0.82
    }
  ]
}
```

| Field | Required | Limits | Notes |
|---|---|---|---|
| `question` | yes | 1 to 4000 characters | The user's text as typed, not intent disambiguation's `search_query` |
| `dataset_ids` | yes | 1 to 20 UUIDs | The datasets cross-dataset discovery returned; duplicates are dropped |
| `chunks` | no | up to 100 | The hits cross-dataset discovery returned. Omit or send `[]` when there are none |
| `chunks[].content` | yes | 1 to 20000 characters | |
| `chunks[].dataset_id` | yes | UUID | |
| `chunks[].object_id`, `similarity`, `metadata` | no | | Unknown fields are ignored |

The Gateway's cross-dataset discovery result maps onto `chunks` one to one:

| Gateway `CrossDatasetDiscovery` | `chunks[]` |
|---|---|
| `Dataset.Id` | `dataset_id` |
| `Hits[].Content` | `content` |
| `Hits[].ObjectId` | `object_id` |
| `Hits[].Similarity` | `similarity` |

### Response

```json
{
  "answer": "**Mock answer.** The chat orchestrator does not compute answers yet.\n\n> Which teaching methods ...",
  "sources": [
    {"dataset_id": "9b25bc46-8bd3-4f7f-94b4-52dbc38c130f", "name": "MathE course material", "object_id": null}
  ],
  "steps": [
    {"action": "load_profile", "status": "ok", "dataset_id": "9b25bc46-8bd3-4f7f-94b4-52dbc38c130f", "detail": null, "latency_ms": 180},
    {"action": "final_answer", "status": "ok", "dataset_id": null, "detail": "Mock answer; the answer agent is not implemented yet.", "latency_ms": 0}
  ],
  "mode": "mock",
  "model": null
}
```

| Field | Meaning | What the UI does with it |
|---|---|---|
| `answer` | The reply, in Markdown | Render it as Markdown |
| `sources` | Datasets (later also files or passages) the answer draws on | Link to the dataset pages |
| `steps` | What the service did, in order; `status` is `ok` or `failed`, `detail` is safe to show | Optionally a "how this was answered" view; a note when a dataset could not be read |
| `mode` | `mock` for now | While `mock`, mark the answer as a placeholder |
| `model` | The LLM that wrote the answer, `null` for mocks | Diagnostics only |

New fields may be added while the agent is built. Clients must ignore unknown fields.

### Status Codes

| Status | When | Gateway handling |
|---|---|---|
| 200 | An answer was produced. Datasets the user may not read are left out and listed as failed `load_profile` steps, not as an error | Return the result |
| 401 | Token missing, expired, wrong issuer, or without the `dg-chat-orchestrator` audience | A configuration problem (AAI scope); treat as an underpinning failure |
| 403 | Token without a user or privileged realm role | Should not happen behind the Gateway's own permission check |
| 422 | Invalid body (see the limits above) | Validate in the Gateway's lookup validator first |
| 503 | The AAI's signing keys could not be fetched | Underpinning failure; retrying later may succeed |

Details: [Status & Error Codes](error-codes.md).

## Authentication and Dataset Access

1. The Gateway exchanges the user's token with scope `datagems`, as it does for intent
   disambiguation (`service-intent-disambiguation.json`).
2. The service checks the token: signature, issuer, expiry, audience
   `dg-chat-orchestrator`, and a realm role (`user`, `dg_user`, or `dg_admin`,
   `dg_system`, `dg_dataset-curator`). See [Security](security.md).
3. The service forwards **the same token** to DMM to read each dataset's profile. DMM
   requires the audience `data-model-management-api` and passes the token on to MoMa,
   which applies the user's dataset permissions.

So the exchanged token must carry **both** `dg-chat-orchestrator` and
`data-model-management-api`. Adding a `dg-chat-orchestrator` client to the `datagems`
client scope in both realms (`dev`, `app`) gives it both.

## Gateway Changes (dg-app-api)

Each step copies what exists for intent disambiguation, in the file named.

| # | What | Template |
|---|---|---|
| 1 | Configuration file `service-chat-orchestrator.json` *(suggested)*, see below | `Configuration/service-intent-disambiguation.json` |
| 2 | Load it in `Program.cs` (the three `AddJsonFileInPaths` lines) | `Program.cs`, "service intent disambiguation" |
| 3 | Register the service in `Startup.cs` | `.AddIntentDisambiguationServices(...)` |
| 4 | `ChatOrchestratorHttpService` *(suggested)*: token exchange, POST, correlation header, error mapping | `App/Service/IntentDisambiguation/IntentDisambiguationHttpService.cs` |
| 5 | Request/response models with the JSON names above (`snake_case`) | `App/Service/IntentDisambiguation/Model/` |
| 6 | A permission, e.g. `CanExecuteChatOrchestrator` *(suggested)*, in `permissions.json` | `CanExecuteIntentDisambiguation` |
| 7 | Dataset check: the user may use every requested dataset id | `DisambiguateIntentAsync`, `EffectiveContextAffiliatedDatasets` |
| 8 | Endpoint under `/api/search`, e.g. `POST /api/search/answer` *(suggested)*, with lookup validator and censor | `SearchController.DisambiguateIntentAsync` / `SimpleExploreAsync` |
| 9 | Conversation entries: a query and a response kind, versioned payloads | `ConversationMessageKind`, `IntentDisambiguation*ConversationEntry` |
| 10 | Accounting resource | `KnownResources.IntentDisambiguation`, `AccountingInfo` |
| 11 | `UnderpinningServiceType` value and its name `dg-chat-orchestrator` in `ErrorHandlingMiddleware` | `UnderpinningServiceType.IntentDisambiguation` |
| 12 | `ChatOrchestratorBaseUrl` *(suggested)* in the dev and prod ConfigMaps | `IntentDisambiguationBaseUrl` in `dg-app-api-deployment-*` |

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

**Where the hits come from.** Two ways, the Gateway team's choice:

- **(a) The UI sends them** with the question and dataset ids, as it sends `datasetIds`
  to `in-data-explore` today. Simplest; the request carries the hit texts.
- **(b) The Gateway reads them** from the conversation's last cross-dataset response
  entry. Smaller requests, and the hits cannot be edited by the client, but the Gateway
  must look the entry up (and the UI must have projected `content`).

**Timeouts.** The Gateway's `HttpClient:Timeout` is 600 s (`http-client.json`), and the
service's ingress allows 300 s. Mock answers take well under a second; agent answers will
take several LLM calls. If the agent turns out slow, streaming progress is an option (see
the open questions).

## UI Changes (dg-app-ui)

In `src/components/Chat/Chat.tsx`:

- **New question** (intent `question`): keep creating the conversation and calling
  cross-dataset search; then call the new Gateway endpoint with the user's text, the
  found dataset ids and their hits, instead of `searchInDataExplore`.
- **Follow-up in an existing conversation**: today this calls `in-data-explore` with
  the selected datasets. Call the new endpoint with the selected dataset ids and no hits
  (see the open questions).
- **Render** `answer` as Markdown; show `sources` as dataset links; show a short note when
  a `load_profile` step failed ("1 dataset could not be read"); while `mode` is `mock`,
  label the answer as a placeholder.
- Add the API call next to `searchInDataExplore` in `src/hooks/useApi.ts`.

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
       "dataset_ids": ["<dataset id>"]}'
```

A dataset id the token's user may not see comes back as a failed `load_profile` step.

## Checklist

| Owner | Item |
|---|---|
| ATHENA RC | Deploy `v0.1.0` on dev (Vault path `athenarc/dg-chat-orchestrator` with the SCAYLE credentials); later prod |
| AAI administrators | `dg-chat-orchestrator` client in the `datagems` scope, `dev` and `app` realms |
| Gateway (CITE) | Steps 1 to 12 above; choose (a) or (b) for the hits |
| UI | Call the new endpoint for questions and follow-ups; render the answer |
| ATHENA RC | Replace the mock with the answer agent; the contract stays |

## Open Questions

1. **Hits**: sent by the UI (a) or read by the Gateway from the conversation (b)?
2. **Follow-ups**: should a follow-up carry the earlier turns (questions and answers)?
   The request has no field for them yet. Should it re-run cross-dataset discovery for
   new hits, or reuse the conversation's datasets without hits?
3. **Streaming**: one response at the end, or progress events per agent step (which the
   Gateway would have to pass through)?
4. **In-dataset discovery**: does `in-data-explore` stay for the cases it already handles,
   or does the chat orchestrator replace it for all questions?
