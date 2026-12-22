# Chat Orchestrator

[![Commit activity](https://img.shields.io/github/commit-activity/m/datagems-eosc/dg-chat-orchestrator)](https://github.com/datagems-eosc/dg-chat-orchestrator/commits)
[![License](https://img.shields.io/github/license/datagems-eosc/dg-chat-orchestrator)](https://github.com/datagems-eosc/dg-chat-orchestrator/blob/main/LICENSE)

This is the documentation site for the Chat Orchestrator service. The service is part of the wider [DataGEMS](https://datagems.eu/) platform.

When a user asks the DataGEMS chat a **question**, rather than asking for datasets, the
platform needs an answer computed from the datasets the user selected. This service
produces that answer: it takes the question and the selected datasets, and replies with
typed outputs, starting with a Markdown answer.

!!! warning "Status: scaffold"

    An LLM agent on SCAYLE answers from the selected datasets, as described in
    [Architecture](architecture.md). It has been tested end to end on mock data, not yet
    in the dev cluster.

## Where It Sits

```mermaid
flowchart LR
    UI[DataGEMS UI] --> GW[Gateway API]
    GW --> ID[Intent disambiguation]
    GW --> CDD[Cross-dataset discovery]
    GW -->|question, dataset ids| CO[Chat orchestrator]
    CO -->|profiles, caller's token| DMM[DMM]
    CO -->|passage searches, caller's token| CDD
    DMM --> MoMa[(MoMa)]
    CO -->|LLM calls| SC[SCAYLE LLM API]
```

1. Intent disambiguation classifies the input. Only a `question` reaches this service;
   a `dataset_search` stops at cross-dataset discovery.
2. The user selects datasets, by browsing or from cross-dataset discovery's suggestions.
3. The Gateway calls `POST /api/v1/answer` with the question and the selected dataset
   ids, using a token for the user.
4. The service reads each dataset's profile from DMM with that token, so only datasets the
   user may see are used, searches cross-dataset discovery for the passages each text step
   needs, then writes the answer.

## Key Features

- **Typed outputs** in an `execution` section: a Markdown answer and the datasets used;
  errors in the DataGEMS common error format.
- **The user's permissions apply**: profiles are read with the caller's own token.
- **Tool-using agent** (planned): an LLM that loops over a passage question-answering tool
  and a CSV/Excel question-answering tool until it has an answer.
- **Platform-native**: DataGEMS AAI bearer tokens, the Gateway's `x-tracking-correlation`
  header (forwarded to DMM), structured JSON logs and Kubernetes probes.
