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

### Request

```json
{
  "question": "Which teaching methods does the course recommend?",
  "dataset_ids": ["9b25bc46-8bd3-4f7f-94b4-52dbc38c130f"],
  "chunks": [
    {
      "content": "Students work in pairs on worked examples...",
      "dataset_id": "9b25bc46-8bd3-4f7f-94b4-52dbc38c130f",
      "object_id": "38d53b0e-c88f-4509-aeea-f9cfa189eab2",
      "similarity": 0.82,
      "metadata": {}
    }
  ]
}
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `question` | string | yes | 1 to 4000 characters, trimmed |
| `dataset_ids` | UUID[] | yes | 1 to 20; duplicates are dropped |
| `chunks` | object[] | no | Up to 100. The fields of cross-dataset discovery's search results; unknown fields are ignored |
| `chunks[].content` | string | yes | 1 to 20000 characters |
| `chunks[].dataset_id` | UUID | yes | |
| `chunks[].object_id`, `similarity`, `metadata` | | no | |

### Response

```json
{
  "answer": "**Mock answer.** The chat orchestrator does not compute answers yet.\n\n> ...",
  "sources": [
    {"dataset_id": "9b25bc46-8bd3-4f7f-94b4-52dbc38c130f", "name": "Athens weather", "object_id": null}
  ],
  "steps": [
    {"action": "load_profile", "status": "ok", "dataset_id": "9b25bc46-...", "detail": null, "latency_ms": 180},
    {"action": "final_answer", "status": "ok", "dataset_id": null, "detail": "Mock answer; ...", "latency_ms": 0}
  ],
  "mode": "mock",
  "model": null
}
```

| Field | Notes |
|---|---|
| `answer` | Markdown, to render as is |
| `sources` | Datasets (later also files or passages) the answer draws on |
| `steps` | What was done, in order. `status` is `ok` or `failed`; `detail` is safe to show |
| `mode` | `mock` for now |
| `model` | The LLM that wrote the answer; `null` for mocks |

The schema is still young: fields may be added while the agent is built. Callers should
ignore fields they do not know.
