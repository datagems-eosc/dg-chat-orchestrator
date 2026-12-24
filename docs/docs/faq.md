# FAQ

**Is this the orchestration that will run as an Analytical Pattern in DMM?**
No. It is a separate service for the question flow, so the chat can answer questions now.
If the flow later becomes an Analytical Pattern executed by DMM, the agent and its tools
can move with it. Questions on ERA5-Land alone already run as an Analytical Pattern
through DMM, which calls in-dataset discovery, runs the query and keeps the AP in its AP
log.

**Why does an ERA5-Land question take longer?**
DMM runs in-dataset discovery's weather agent (25 to 45 s on dev), then the query again
to store its result, and it runs one query at a time for the whole platform. A question
on ERA5-Land alone that is not about the weather currently ends in a timeout: see the
known issue in [API Overview](api-overview.md#timing).

**Why does it call DMM and not MoMa directly?**
DMM is the platform's entry point to MoMa and offers the profile as Croissant
(`format=croissant`). Either way the caller's token is forwarded, so the user's dataset
permissions apply.

**Why are some of my datasets missing from the answer?**
Their profiles could not be read: see the failed entries (`status` 1) in the response, with their `error` and [Status & Error Codes](error-codes.md).

**Which LLM does it use?**
`AGENT_MODEL` on SCAYLE, `qwen3.8-flash-next` by default. The agent needs a model that
supports tool calling through SCAYLE's API; `make test-live` checks this.
