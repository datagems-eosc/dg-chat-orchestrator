# API Overview

All paths are relative to the service's base URL, e.g.
`https://datagems-dev.scayle.es/dg-chat-orchestrator` on dev.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/answer` | Bearer | Answer a question from the given datasets |
| GET | `/` | none | Liveness |
| GET | `/monitoring/ready` | none | Readiness; depends on neither SCAYLE nor DMM |
| GET | `/monitoring/health-check` | none | SCAYLE, model and DMM status; always 200 |
| GET | `/swagger`, `/redoc`, `/openapi.json` | none | API documentation |

## POST /api/v1/answer

Names are camelCase, like the rest of the platform. The request and response follow the
shape agreed in dg-app-ui#421 and dg-feature-tracking#4: an `execution` section with typed
outputs. Errors follow the common error format, see [Error Codes](error-codes.md).

### Request

```json
{
  "conversationId": "7d0c4f6e-2b1a-4c9e-9f3d-5a8e1c2b7d40",
  "question": "What was the average temperature in Athens each month in summer 2024?",
  "datasetIds": ["9b25bc46-8bd3-4f7f-94b4-52dbc38c130f"]
}
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `conversationId` | UUID | no | The chat the question belongs to; returned unchanged |
| `question` | string | yes | 1 to 4000 characters, trimmed |
| `datasetIds` | UUID[] | yes | The datasets selected for this question, 1 to 20; duplicates are dropped |

Unknown fields are ignored.

### Response, 200

```json
{
  "conversationId": "7d0c4f6e-2b1a-4c9e-9f3d-5a8e1c2b7d40",
  "execution": {
    "status": "complete",
    "outputs": [
      {"id": "answer", "type": "markdown", "data": "### Average temperature in Athens, summer 2024\n\n..."}
    ],
    "errors": []
  }
}
```

| Field | Notes |
|---|---|
| `conversationId` | The request's, when it sent one |
| `execution.status` | `complete`, or `partial` when part of the input could not be used (a dataset that could not be read); the reasons are in `errors` |
| `execution.outputs` | One entry per output, rendered by `type` (below) |
| `execution.errors` | Problems that did not stop the answer, in the common error format |

| Output `type` | `id` | `data` |
|---|---|---|
| `markdown` | `answer` | The answer, in Markdown without raw HTML. When the datasets do not cover the question, it says what they do not cover |

Fields that have no value are left out. Callers should ignore outputs and fields they do
not know.
