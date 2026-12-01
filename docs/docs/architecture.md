# Architecture

## Components

| Module | Role |
|---|---|
| `routes/answer.py` | `POST /api/v1/answer`: validates the request and the caller, calls the agent |
| `agent/agent.py` | The answer agent. Today: loads profiles, returns a mock answer |
| `agent/tools.py` | Tool interfaces offered to the LLM: `chunk_qa`, `tabular_qa` |
| `clients/dmm.py` | Reads dataset profiles from DMM with the caller's token |
| `llm/scayle.py` | SCAYLE client (OpenAI-compatible): LDAP login, token renewal, one retry, tool calling |
| `auth.py` | Validates DataGEMS AAI tokens and keeps the raw token for forwarding |

## What Happens Today (mock)

```mermaid
sequenceDiagram
    participant GW as Gateway
    participant CO as Chat orchestrator
    participant DMM
    GW->>CO: POST /api/v1/answer (question, dataset_ids, chunks)
    CO->>CO: validate token (aud dg-chat-orchestrator, role)
    par one call per dataset
        CO->>DMM: GET /api/v1/dataset/get/{id}?format=croissant (caller's token)
        DMM-->>CO: profile, or 401/403/404
    end
    CO-->>GW: mock Markdown answer, sources, steps
```

A dataset whose profile cannot be read (no permission, not found, DMM down) is left out
and shows up as a failed `load_profile` step. The request still succeeds.

## The Answer Agent (planned)

The agent is an LLM on SCAYLE that is given the question, the profiles (which files and
columns each dataset has) and the passages, and a set of tools. It loops:

```mermaid
flowchart TD
    S[Question, profiles, passages] --> P[LLM: decide next step]
    P -->|tool call| T{Which tool}
    T -->|chunk_qa| C[Answer from the passages]
    T -->|tabular_qa| X[Answer over one CSV / Excel file]
    C --> R[Add the result to the conversation]
    X --> R
    R --> L{Step limit reached?}
    L -->|no| P
    L -->|yes| F
    P -->|final answer| F[Markdown answer, sources, steps]
```

| Tool | Input | Answers from |
|---|---|---|
| `chunk_qa` | a (sub-)question, optionally a dataset id | the passages cross-dataset discovery returned |
| `tabular_qa` | a (sub-)question, a dataset id, a file id from the profile | one CSV or Excel file of the dataset |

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
