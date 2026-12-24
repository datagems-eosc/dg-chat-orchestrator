# API Overview

All paths are relative to the service's base URL, e.g.
`https://datagems-dev.scayle.es/dg-chat-orchestrator` on dev.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/answer` | Bearer | Answer a question from the given datasets |
| GET | `/` | none | Liveness |
| GET | `/monitoring/ready` | none | Readiness; depends on neither SCAYLE nor DMM |
| GET | `/monitoring/health-check` | none | SCAYLE, model, DMM, CDD and (when set) IDD status; always 200 |
| GET | `/swagger`, `/redoc`, `/openapi.json` | none | API documentation |

## POST /api/v1/answer

Names are camelCase, like the rest of the platform. The response is the Gateway's
`InDataExplore` model, so the Gateway can call this service in place of in-dataset
discovery's `explore`. Errors follow the common error format, see
[Error Codes](error-codes.md).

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
| `conversationId` | UUID | no | The chat the question belongs to, for the logs; not returned (the Gateway keeps the conversation) |
| `question` | string | yes | 1 to 4000 characters, trimmed |
| `datasetIds` | UUID[] | yes | The datasets selected for this question, 1 to 20; duplicates are dropped |

Unknown fields are ignored.

### Response, 200

The Gateway's `InDataExplore` model: what `POST /api/search/in-data-explore` returns
in `result` today, built from in-dataset discovery's answer (dg-app-api
`Model/InDataExplore.cs`). The Gateway can return it as it comes, and the UI reads it as
it reads that endpoint (dg-app-ui `lib/answerParts/readAnswer.ts`).

An answer from the agent (any selection other than ERA5-Land alone):

```json
{
  "question": "Which station recorded the highest temperature in 2017?",
  "status": 0,
  "statusName": "Success",
  "entries": [
    {
      "process": {"kind": 0, "kindName": "None"},
      "result": {"kind": 2, "kindName": "Markdown", "markdown": "### Highest temperature in 2017\n\n..."},
      "status": 0,
      "statusName": "Success"
    }
  ]
}
```

An answer from in-dataset discovery (ERA5-Land alone), as the Gateway builds it:

```json
{
  "question": "What was the average mean temperature in Zurich in 2020?",
  "data": {"InputParams": null},
  "status": 0,
  "statusName": "Success",
  "entries": [
    {
      "process": {"kind": 1, "kindName": "Sql",
                  "sql": {"reasoning": "dail;validator", "query": "SELECT AVG(mt.tmean) - 273.15 AS avg_tmean_celsius FROM meteo_tmean AS mt WHERE ..."}},
      "result": {"kind": 1, "kindName": "Table",
                 "table": {"columns": [{"columnNumber": 0, "name": "avg_tmean_celsius"}],
                           "rows": [{"rowNumber": 0, "cells": [{"column": "avg_tmean_celsius", "value": 10.440176525011736}]}]}},
      "status": 0,
      "statusName": "Success"
    }
  ]
}
```

| Field | Notes |
|---|---|
| `question` | The question |
| `data.InputParams` | ERA5-Land answers only: the coordinates in-dataset discovery used, as it returned them (`[{lat, lon}]` or `null`) |
| `status`, `statusName` | `0` `Success` when at least one entry succeeded, else `1` `Error` |
| `entries[].status`, `statusName` | `0` `Success` or `1` `Error` |
| `entries[].process` | `kind` `1` (`Sql`) with `sql.query`, the SQL that was run (and `sql.reasoning`, `sql.pattern` when in-dataset discovery sent them), or `0` (`None`) |
| `entries[].result` | `kind` `1` (`Table`) with `table.columns` and `table.rows[].cells`, every row; `2` (`Markdown`) with `markdown`, the answer in Markdown without raw HTML; `0` (`None`) with only a `message` |
| `entries[].error` | Failed entries only, not in the Gateway's model: why, in the common error format |

A selected dataset that could not be used (no search grant, profile not readable) is a
failed entry (`status` `1`, `result.kind` `0`) with a `message` the user may see and its
`error`. A question in-dataset discovery cannot answer is a failed entry too, with its
`message`. The other entries still answer: the response is 200.

Fields that have no value are left out, as the Gateway does. Callers should ignore
fields and kinds they do not know.
