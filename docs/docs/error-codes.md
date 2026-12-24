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
| `FORBIDDEN` | 403 | user | The token has none of the realm roles `dg_user`, `dg_admin`, `dg_system`, `dg_dataset-curator` | Ask a DataGEMS administrator for access |
| `NO_DATASET_ALLOWED` | 403 | user | The caller holds neither `dg_ds-search` nor `dg_ds-power-search` on any of the selected datasets. `context.datasetIds` lists them, `context.grants` the levels accepted | Select datasets you may search, or ask their owner for access |
| `NOT_FOUND` | 404 | system | Unknown path | |
| `METHOD_NOT_ALLOWED` | 405 | system | Wrong HTTP method | |
| `GATEWAY_ERROR` | 424 | system | The caller's dataset grants could not be read from the Gateway API. `causes` holds the Gateway's error. It is not reported as missing permissions | Retry later |
| `IDD_ERROR` | 424 | system | ERA5-Land question only: DMM or in-dataset discovery behind it could not be reached or failed. `causes` holds DMM's error, then IDD's (for example `UPSTREAM_UNAVAILABLE` when its language model is down) | Retry later |
| `NO_DATASET_READABLE` | 424 | user | None of the selected datasets could be read. `context.datasetIds` lists them; `causes` holds DMM's errors | Select other datasets |
| `LLM_UNAVAILABLE` | 424 | system | The language model could not be reached, refused the call, or stopped before writing a reply. `causes` says which | Retry later |
| `LLM_TIMEOUT` | 504 | system | The language model did not answer in time | Retry later |
| `ANSWER_TIMEOUT` | 504 | user | The answer took longer than `AGENT_TIME_BUDGET` seconds, or, for an ERA5-Land question, DMM and in-dataset discovery took longer than `ERA5LAND_TIMEOUT` | Ask a narrower question |
| `IDENTITY_PROVIDER_UNAVAILABLE` | 503 | system | The AAI signing keys could not be fetched, so the token could not be checked | Retry shortly |
| `INTERNAL_ERROR` | 500 | system | An unexpected error | Report the correlation id |
| `UPSTREAM_ERROR` | (in `causes`) | system | A called service that gave no error in the common format: `scayle-llm`, or the Gateway, DMM, cross-dataset discovery and in-dataset discovery when they answer otherwise | |

## Not Failures

These come back as **200**:

- **The datasets do not cover the question:** the `markdown` entry says what they do not
  cover.
- **In-dataset discovery cannot answer an ERA5-Land question:** a failed entry
  (`status` 1) with its `message`.
- **A selected dataset cannot be used or read:** the answer uses the others, and a
  failed entry (`status` 1, `result.kind` 0) carries the user's `message` and the error
  as `error`:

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

| Why | `code` |
|---|---|
| The caller holds neither `dg_ds-search` nor `dg_ds-power-search` on it (checked before DMM is called; `context.grants` lists the levels accepted, and there are no `causes`) | `DATASET_NOT_ALLOWED` |
| DMM answered 401 or 403 | `DATASET_NOT_ALLOWED` |
| DMM answered 404 | `DATASET_NOT_FOUND` |
| DMM answered another status, could not be reached, or sent an unreadable payload | `DATASET_NOT_READABLE` |

The DMM status and error are also logged at `WARNING` with the request's correlation id.
