# API Overview

All paths are relative to the service's base URL, e.g.
`https://datagems-dev.scayle.es/dg-chat-orchestrator` on dev.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/answer` | Bearer | Answer a question from the given datasets |
| GET | `/` | none | Liveness |
| GET | `/monitoring/ready` | none | Readiness; depends on neither SCAYLE nor DMM |
| GET | `/monitoring/health-check` | none | SCAYLE, model, DMM and CDD status; always 200 |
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
| `steps` | How the answer was found, not in the Gateway's model (below) |

A selected dataset that could not be used (no search grant, profile not readable) is a
failed entry (`status` `1`, `result.kind` `0`) with a `message` the user may see and its
`error`. The other entries still answer: the response is 200, and `status` is `0` while
one entry succeeded:

```json
{
  "question": "How many cities are in the meteorological data?",
  "status": 0,
  "statusName": "Success",
  "entries": [
    {
      "process": {"kind": 0, "kindName": "None"},
      "result": {"kind": 0, "kindName": "None",
                 "message": "One of the selected datasets could not be used: you are not allowed to search its content."},
      "status": 1,
      "statusName": "Error",
      "error": {"source": "dg-chat-orchestrator", "code": "DATASET_NOT_ALLOWED", "visibility": "user",
                "message": "One of the selected datasets could not be used: you are not allowed to search its content.",
                "context": {"datasetId": "b4a9ecc7-03d3-4f3e-b6a9-56a9566f0263",
                            "grants": ["dg_ds-power-search", "dg_ds-search"]},
                "correlationId": "edc5df5a-e1e0-4663-8a50-e3a1e496865a", "causes": []}
    },
    {
      "process": {"kind": 0, "kindName": "None"},
      "result": {"kind": 2, "kindName": "Markdown",
                 "markdown": "**54 cities** are represented in the meteorological data. ..."},
      "status": 0,
      "statusName": "Success"
    }
  ]
}
```

**No answer.** When the data does not cover the question, the agent says so in a
Markdown entry, like any answer. On ERA5-Land alone, a question in-dataset discovery
cannot answer (`QUESTION_UNANSWERABLE`), or a query without rows, is a failed entry with
`result.kind` `0` and its `message`, e.g. "The question cannot be answered from this
dataset."; with no other entry, `status` is `1`. A caller shows that message, never an
empty answer.

### Errors

A request that cannot be answered at all is a 4XX or 5XX in the common error format,
without `entries`. For example, without a token (401):

```json
{
  "source": "dg-chat-orchestrator",
  "code": "UNAUTHORIZED",
  "visibility": "user",
  "message": "You need to sign in to ask questions.",
  "context": {"reason": "Missing bearer token"},
  "correlationId": "3100ae0d-50ea-44b3-92ff-a83480d07ded",
  "causes": []
}
```

The codes and when each one is returned: [Status & Error Codes](error-codes.md).

### Timing

On dev, an agent answer takes 5 to 50 s (text searches are the slow part), and an
ERA5-Land answer 25 to 45 s. The agent stops at `AGENT_TIME_BUDGET` (180 s) and an
ERA5-Land question at `ERA5LAND_TIMEOUT` (180 s), with `504 ANSWER_TIMEOUT`. One plain
request is enough; a caller's timeout should be above 180 s.

**Known issue (in-dataset discovery v1.9.0):** for a question that is not about the
weather, on ERA5-Land alone, in-dataset discovery's `explore4ap` does not answer within
300 s (its `GET /explore` refuses the same question with `QUESTION_UNANSWERABLE` in about
90 s). Such a question ends in `504 ANSWER_TIMEOUT` until in-dataset discovery fixes it.

Fields that have no value are left out, as the Gateway does. Callers should ignore
fields and kinds they do not know.

### Steps

`steps` lists what was done to answer, one step per action, in order:

```json
"steps": [
  {"step": 1, "type": "plan", "status": "ok", "title": "Planned the answer",
   "plan": "1. tabular_qa on stations.csv and daily.csv: ..."},
  {"step": 2, "type": "tool", "status": "ok",
   "title": "Queried tables in \"Weather stations\"", "summary": "1 row",
   "tool": "tabular_qa",
   "input": {"question": "Which station had the highest t_max in 2017?",
             "dataset": "Weather stations"},
   "output": {"resultName": "r1", "sql": "SELECT ...", "rowCount": 1,
              "columns": ["station", "t_max"], "rows": [["ST3", 36.5]]}},
  {"step": 3, "type": "answer", "status": "ok", "title": "Wrote the answer",
   "summary": "Finished normally"}
]
```

| Field | Notes |
|---|---|
| `step`, `type`, `status` | The number from 1; `plan`, `tool` or `answer`; `ok` or `failed` |
| `title`, `summary` | One line each, to show as they are: what was done and how it went. The `answer` step's `summary` says why the agent stopped (e.g. `Stopped at the step limit`) |
| `plan` | `plan` steps: the plan in Markdown, up to 4000 characters |
| `tool`, `input` | `tool` steps: the tool and its input, with the dataset's name instead of its id. The tables `tabular_qa` used are in its `output.sql` |
| `output` | `tabular_qa`: `resultName` (later steps name it in `inputs`), `sql`, `rowCount` (all rows), `columns` and the first 20 `rows`. `text_qa`: `found`, `answer` and `sources`, the passages the answer cites: each `number` (`[1]` in `answer`) and its `text` |
| `error` | Failed `tool` steps, instead of `output`: a short text without technical details, which are in the logs |

An ERA5-Land answer has one `tool` step, `in_dataset_discovery`, with the question, the
SQL, `rowCount` and `columns`; its rows are in `entries`. Datasets that could not be used
are failed entries, not steps. Error responses (4XX, 5XX) have no steps.
