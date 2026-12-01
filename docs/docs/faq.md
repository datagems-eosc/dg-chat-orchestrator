# FAQ

**Is this the orchestration that will run as an Analytical Pattern in DMM?**
No. It is a separate service for the question flow, so the chat can answer questions now.
If the flow later becomes an Analytical Pattern executed by DMM, the agent and its tools
can move with it.

**Why does it call DMM and not MoMa directly?**
DMM is the platform's entry point to MoMa and offers the profile as Croissant
(`format=croissant`). Either way the caller's token is forwarded, so the user's dataset
permissions apply.

**Why are some of my datasets missing from the answer?**
Their profiles could not be read: see the failed `load_profile` steps in the response and
[Status & Error Codes](error-codes.md).

**Why does it answer with "Mock answer"?**
`ANSWER_MODE` is `mock`, the only mode so far. The answer agent is not built yet.

**Which LLM does it use?**
`AGENT_MODEL` on SCAYLE, `qwen3.8-flash-next` by default. The agent needs a model that
supports tool calling through SCAYLE's API; `make test-live` checks this.
