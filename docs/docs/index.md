# Chat Orchestrator

[![Commit activity](https://img.shields.io/github/commit-activity/m/datagems-eosc/dg-chat-orchestrator)](https://github.com/datagems-eosc/dg-chat-orchestrator/commits)
[![License](https://img.shields.io/github/license/datagems-eosc/dg-chat-orchestrator)](https://github.com/datagems-eosc/dg-chat-orchestrator/blob/main/LICENSE)

This is the documentation site for the Chat Orchestrator service. The service is part of the wider [DataGEMS](https://datagems.eu/) platform.

When a user asks the DataGEMS chat a **question**, rather than asking for datasets, the
platform needs an answer computed from the datasets the user selected. This service
produces that answer: it takes the question and the selected datasets, and replies in
the Gateway's `InDataExplore` model, the one the chat reads today.

!!! note "Status: v1.1.0"

    An LLM agent on SCAYLE answers from the selected datasets, as described in
    [Architecture](architecture.md), as one Markdown entry. Questions on ERA5-Land
    alone go to in-dataset discovery's weather agent, as an Analytical Pattern through
    DMM, and come back as a table with its SQL. Every answer lists its `steps`. Table
    entries for the agent's own queries and suggested datasets are planned for the next
    releases (dg-app-ui#421).

## Where It Sits

```mermaid
flowchart LR
    UI[DataGEMS UI] --> GW[Gateway API]
    GW --> ID[Intent disambiguation]
    GW --> CDD[Cross-dataset discovery]
    GW -->|question, dataset ids| CO[Chat orchestrator]
    CO -->|profiles; ERA5-Land APs, caller's token| DMM[DMM]
    CO -->|passage searches, caller's token| CDD
    DMM --> MoMa[(MoMa)]
    DMM -->|explore4ap| IDD[In-dataset discovery]
    CO -->|LLM calls| SC[SCAYLE LLM API]
```

1. Intent disambiguation classifies the input. Only a `question` reaches this service;
   a `dataset_search` stops at cross-dataset discovery.
2. The user selects datasets, by browsing or from cross-dataset discovery's suggestions.
3. The Gateway calls `POST /api/v1/answer` with the question and the selected dataset
   ids, using a token for the user.
4. The service keeps the datasets the user may search (their context grants, read from
   the Gateway), reads each one's profile from DMM with the user's token, searches
   cross-dataset discovery for the passages each text step needs, queries the tables
   each table step needs, then writes the answer. When ERA5-Land is the only dataset,
   it sends DMM an Analytical Pattern for in-dataset discovery instead.

## Key Features

- **The Gateway's `InDataExplore` model**: a Markdown entry from the agent, or a table
  entry with its SQL from in-dataset discovery (ERA5-Land alone), so the Gateway can
  return it as it comes; errors in the DataGEMS common error format.
- **The user's permissions apply**: only datasets the user holds a search grant on are
  used, and profiles and passages are read with the user's own token.
- **Tool-using agent**: an LLM that plans, then calls `text_qa` (passages from
  cross-dataset discovery) and `tabular_qa` (read-only SQL over a dataset's files or
  database) step by step until it has an answer.
- **Platform-native**: DataGEMS AAI bearer tokens, the Gateway's `x-tracking-correlation`
  header (forwarded to DMM), structured JSON logs and Kubernetes probes.

## Contact

For any questions, you can consult the [FAQ](faq.md), check if there is a relevant
[issue](https://github.com/datagems-eosc/dg-chat-orchestrator/issues) answering your
question or contact the [DataGEMS Help Desk](https://datagems.eu/contact-us/).
