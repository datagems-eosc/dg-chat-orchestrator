# Architecture

## Components

| Module | Role |
|---|---|
| `routes/answer.py` | `POST /api/v1/answer`: validates the request and the caller, calls the agent |
| `schemas.py` | The request (camelCase names), and the agent's internal result |
| `in_data_explore.py` | The response: the Gateway's `InDataExplore` model, built from the agent's answer or from in-dataset discovery's |
| `errors.py` | Errors in the common error format: the codes, the handlers for every 4XX/5XX, and the `causes` built from DMM, cross-dataset discovery and SCAYLE |
| `agent/agent.py` | The answer agent: loads profiles, plans, calls the tools step by step, writes the answer |
| `agent/prompts.py` | What the agent tells the LLM |
| `agent/tools.py` | The tools offered to the LLM: `text_qa`, `tabular_qa` |
| `steps.py` | The steps shown in the response: the plan, each tool call, the answer |
| `qa/text_qa.py` | Searches cross-dataset discovery for its question, in one dataset, with the caller's token, and answers only from the passages that search returns |
| `qa/tabular/` | Answers over the tables of one dataset: `TabularQA` has the LLM write one DuckDB `SELECT` that joins the tables it needs. `store.py` attaches them read-only: the dataset's files (read from `DATA_ROOT`, `/s3` in Kubernetes, and only read; loaded into a DuckDB database per dataset, one table per file, in a temporary folder of the request's own that is deleted when the request ends: `TableSession`), the PostgreSQL database a profile names (`dg:DatabaseConnection`), through DuckDB's postgres extension with a read-only database user, and the request's results database |
| `qa/tabular/executor.py` | Runs the generated SQL, and nothing else does: a single `SELECT`, without table functions that run SQL text or show settings, on a connection where every source is attached read-only, file and network access are off and the configuration is locked; interrupted at 30 s. No generated Python is run anywhere |
| `qa/results.py` | Each request's results (r1, r2 …), kept as tables in a temporary DuckDB database that is deleted when the request ends; later steps use them by name |
| `profiles.py` | Reads Croissant profiles: files, databases and their tables, columns, the summary the LLM sees |
| `clients/dmm.py` | Reads dataset profiles from DMM with the caller's token |
| `clients/cdd.py` | Searches cross-dataset discovery (`POST /search/`) with the caller's token |
| `llm/scayle.py` | SCAYLE client (OpenAI-compatible): LDAP login, token renewal, one retry, tool calling |
| `llm/text.py` | Reads what the LLM wrote: reasoning blocks, code blocks, JSON |
| `auth.py` | Validates DataGEMS AAI tokens and keeps the raw token for forwarding |

## One Request

```mermaid
sequenceDiagram
    participant GW as Gateway
    participant CO as Chat orchestrator
    participant DMM
    participant LLM as SCAYLE LLM
    participant CDD as Cross-dataset discovery
    GW->>CO: POST /api/v1/answer (question, datasetIds)
    CO->>CO: validate token (aud dg-chat-orchestrator, role)
    par one call per dataset
        CO->>DMM: GET /api/v1/dataset/get/{id}?format=croissant (caller's token)
        DMM-->>CO: profile, or 401/403/404
    end
    CO->>LLM: plan from the profiles
    loop tool rounds
        CO->>LLM: next step
        alt text_qa
            CO->>CDD: search the question in one dataset (caller's token)
        else tabular_qa
            CO->>CO: read-only SQL over the dataset's tables (files from /s3)
        end
    end
    CO->>CO: delete the request's results and table databases
    CO-->>GW: InDataExplore: a Markdown entry, failed entries for unusable datasets
```

A dataset whose profile cannot be read (no permission, not found, DMM down) is left out
and becomes a failed entry with its error. The request still succeeds;
only when no dataset can be read does it fail (`NO_DATASET_READABLE`).

## ERA5-Land Questions

In-dataset discovery (IDD, ZHAW) has a pipeline built for the ERA5-Land dataset: it
finds the places named in the question (Wikidata and OpenStreetMap), turns them into
grid coordinates and writes SQL for the ERA5-Land database, with examples and an
ontology made for it. The agent has none of this, and ERA5-Land's tables are too large
for it to explore. So when ERA5-Land is the only dataset left after the grant check,
the endpoint calls IDD instead of the agent:

```mermaid
sequenceDiagram
    participant GW as Gateway
    participant CO as Chat orchestrator
    participant DMM
    participant IDD as In-dataset discovery
    GW->>CO: POST /api/v1/answer (question, one dataset)
    CO->>CO: validate token, check the dataset grant
    CO->>DMM: GET /api/v1/dataset/get/{id}?format=croissant (caller's token)
    DMM-->>CO: profile: its database is ds_era5_land
    CO->>IDD: GET /explore?question=... (caller's token)
    IDD-->>CO: SQL and the rows it returned
    CO-->>GW: InDataExplore: a table entry with the SQL, as the Gateway builds it
```

- A dataset is ERA5-Land when its profile names the database `ERA5LAND_DATABASE`
  (`ds_era5_land`), the rule IDD itself uses. There are several copies of the dataset,
  and they all name it.
- Any other selection goes to the agent: ERA5-Land with other datasets, or other
  datasets only. So does ERA5-Land when `IDD_BASE_URL` is empty, or when its profile
  cannot be read (the agent then reports that).
- The response is `InDataExplore`, built from IDD's answer exactly as the Gateway's
  `InDataExplorationBuilder` builds it for `in-data-explore`: the SQL in
  `process.sql`, every row in a `table` result, the coordinates in `data.InputParams`.
  When IDD cannot answer (`QUESTION_UNANSWERABLE`, or a query without rows), the entry
  fails with IDD's `message`. The Gateway and the UI do not see which path answered.
- IDD's `GET /explore` does not check dataset grants. This service checks them before
  calling it, with the caller's token, which IDD needs with its audience
  (`in-dataset-discovery`).

## The Answer Agent

The agent is an LLM on SCAYLE that is given the question, the profiles (which files and
columns each dataset has) and a set of tools. It writes a plan, then loops:

```mermaid
flowchart TD
    S[Question, profiles, plan] --> P[LLM: decide next step]
    P -->|tool call| T{Which tool}
    T -->|text_qa| C[Search CDD for the question in one dataset, answer from the passages found]
    T -->|tabular_qa| X[One read-only SQL query over a dataset's tables]
    C --> R[Add the result to the conversation]
    X --> R
    R --> L{Step limit reached?}
    L -->|no| P
    L -->|yes| F
    P -->|final answer| F[InDataExplore: Markdown entry]
```

| Tool | Input | Answers from |
|---|---|---|
| `text_qa` | a complete (sub-)question, with earlier results written in, and a dataset id; optionally an earlier result (`inputs`), a per-value search question (`search_each`, up to 10 values) and how many passages to ask for (`passages`, 1–100) | the passages cross-dataset discovery's search returns for exactly that question (or for each value's question) in that dataset. A dataset with only tables is refused without searching (the search would return only a few of its rows): the agent is told to use `tabular_qa` |
| `tabular_qa` | a (sub-)question, a dataset id, the table ids it needs; optionally earlier results (`inputs`) | the dataset's files or database tables, joined in one read-only SQL query |

Tools are offered in the OpenAI function-calling format (`tools`, `tool_calls`), which
`ScayleClient.complete()` supports. `make test-live` checks that the configured model
actually calls a tool through SCAYLE.

### Open design questions

- **Stopping**: step limit, time budget, and what to answer when the limit is hit.
- **Reading files**: how `tabular_qa` reaches a file (the S3 mount the profiler uses, or a
  DMM/MoMa endpoint) and how large files are handled (sampling, generated code, SQL).
- **Profile size**: Croissant profiles of large datasets may not fit the context; the agent
  may need a condensed view (file list and columns) and a tool to look at more.
- **Conversation context**: whether follow-up questions carry the earlier turns.
- **Response streaming**: whether the Gateway and UI want progress events while the agent
  loops, rather than one response at the end.
