# Status & Error Codes

Every 4XX and 5XX response has a JSON body in the DataGEMS common error format
(dg-feature-tracking#9):

```json
{
  "source": "dg-chat-orchestrator",
  "code": "LLM_UNAVAILABLE",
  "visibility": "system",
  "message": "The language model could not be used to answer the question.",
  "correlationId": "4f0c2a1b-9e7d-4c3a-b6f1-2d8e5a7c0b93",
  "causes": [
    {
      "statusCode": 503,
      "source": "scayle-llm",
      "code": "UPSTREAM_ERROR",
      "visibility": "system",
      "message": "The language model answered HTTP 503."
    }
  ]
}
```

- `visibility: user`: the `message` is written for end users and may be shown as is.
  `system`: show a generic message with the `correlationId`.
- `correlationId` is the request's `x-tracking-correlation`, also returned as a header.
- `causes` lists the errors of the services called, flat, the initial cause last. An
  error in the common format (DMM, cross-dataset discovery) is forwarded unchanged with
  its `statusCode`; any other answer becomes an `UPSTREAM_ERROR` entry, and its body is
  never copied.
- Error responses never contain stack traces, exception text, hosts, connection strings,
  SQL, paths or tokens. Those are logged under the correlation id.

## Codes

| Code | Status | Visibility | Meaning | What the caller can do |
|---|---|---|---|---|
| `VALIDATION_ERROR` | 422 | user | The body failed validation: blank or overlong `question`, missing or empty `datasetIds`, more than 20 datasets, an id that is not a UUID. `context.errors` lists `{field, message}` | Fix the request |
| `UNAUTHORIZED` | 401 | user | Authentication is enabled and the token is missing, expired, wrongly signed, has the wrong issuer, or lacks the `dg-chat-orchestrator` audience. `context.reason` says which | Sign in again |
| `FORBIDDEN` | 403 | user | The token has none of the realm roles `user`, `dg_user`, `dg_admin`, `dg_system`, `dg_dataset-curator` | |
| `NOT_FOUND` | 404 | system | Unknown path | |
| `METHOD_NOT_ALLOWED` | 405 | system | Wrong HTTP method | |
| `NO_DATASET_READABLE` | 424 | user | None of the selected datasets could be read. `context.datasetIds` lists them; `causes` holds DMM's errors | Select other datasets |
| `LLM_UNAVAILABLE` | 424 | system | The language model could not be reached, refused the call, or stopped before writing a reply. `causes` says which | Retry later |
| `LLM_TIMEOUT` | 504 | system | The language model did not answer in time | Retry later |
| `ANSWER_TIMEOUT` | 504 | user | The answer took longer than `AGENT_TIME_BUDGET` seconds | Ask a narrower question |
| `IDENTITY_PROVIDER_UNAVAILABLE` | 503 | system | The AAI signing keys could not be fetched, so the token could not be checked | Retry shortly |
| `INTERNAL_ERROR` | 500 | system | An unexpected error | Report the correlation id |
| `UPSTREAM_ERROR` | (in `causes`) | system | A called service that gave no error in the common format: `scayle-llm`, or DMM and cross-dataset discovery when they answer otherwise | |

## Not Failures

These come back as **200**:

- **The datasets do not cover the question:** the `markdown` output says what they do not
  cover.
- **A selected dataset cannot be read:** the answer uses the others,
  `execution.status` is `partial`, and `execution.errors` has an entry for it:

```json
{
  "source": "dg-chat-orchestrator",
  "code": "DATASET_NOT_ALLOWED",
  "visibility": "user",
  "message": "One of the selected datasets could not be used: you are not allowed to read it.",
  "context": {"datasetId": "c893daaf-680f-4947-88e5-03fd61900795"},
  "correlationId": "4f0c2a1b-9e7d-4c3a-b6f1-2d8e5a7c0b93",
  "causes": [{"statusCode": 403, "source": "data-model-management", "...": "..."}]
}
```

| DMM answer | `code` |
|---|---|
| 401, 403 | `DATASET_NOT_ALLOWED` |
| 404 | `DATASET_NOT_FOUND` |
| other status, unreachable, unreadable payload | `DATASET_NOT_READABLE` |

The DMM status and error are also logged at `WARNING` with the request's correlation id.
