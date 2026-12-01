# Chat Orchestrator

[![Commit activity](https://img.shields.io/github/commit-activity/m/datagems-eosc/dg-chat-orchestrator)](https://github.com/datagems-eosc/dg-chat-orchestrator/commits)
[![License](https://img.shields.io/github/license/datagems-eosc/dg-chat-orchestrator)](https://github.com/datagems-eosc/dg-chat-orchestrator/blob/main/LICENSE)

This is the documentation site for the Chat Orchestrator service. The service is part of the wider [DataGEMS](https://datagems.eu/) platform.

When a user asks the DataGEMS chat a **question**, rather than asking for datasets, the
platform first finds relevant datasets with cross-dataset discovery and then needs an
answer computed from them. This service produces that answer: it takes the question, the
datasets discovery found and the passages it returned, and replies in Markdown.

!!! warning "Status: scaffold"

    The API, authentication, SCAYLE and DMM access, tests and deployments are in place.
    Dataset profiles are read from DMM for real; **the answer itself is a mock**
    (`mode: "mock"`). The answer agent described in [Architecture](architecture.md) is
    the next step.

## Where It Sits

```mermaid
flowchart LR
    UI[DataGEMS UI] --> GW[Gateway API]
    GW --> ID[Intent disambiguation]
    GW --> CDD[Cross-dataset discovery]
    GW -->|question, dataset ids, passages| CO[Chat orchestrator]
    CO -->|profiles, caller's token| DMM[DMM]
    DMM --> MoMa[(MoMa)]
    CO -->|LLM calls| SC[SCAYLE LLM API]
```

1. Intent disambiguation classifies the input. Only a `question` reaches this service;
   a `dataset_search` stops at cross-dataset discovery.
2. Cross-dataset discovery returns datasets and, for text, the matching passages.
3. The Gateway calls `POST /api/v1/answer` with the question, the dataset ids and the
   passages, using a token for the user.
4. The service reads each dataset's profile from DMM with that token, so only datasets the
   user may see are used, then writes the answer.

## Key Features

- **Markdown answers** with the datasets they draw on (`sources`) and a trace of what was
  done (`steps`).
- **The user's permissions apply**: profiles are read with the caller's own token.
- **Tool-using agent** (planned): an LLM that loops over a passage question-answering tool
  and a CSV/Excel question-answering tool until it has an answer.
- **Platform-native**: DataGEMS AAI bearer tokens, the Gateway's `x-tracking-correlation`
  header (forwarded to DMM), structured JSON logs and Kubernetes probes.
