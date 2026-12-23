# server

FastAPI application on Linux. It never talks to Inventor and cannot parse Inventor files.

- `settings.py`, `database.py` (tables and migrations), `credentials.py` (hashing), `errors.py`
- `api/`: HTTP routes, accounts and role checks (docs/accounts.md). Keep logic out of routes.
- `files/`: content-addressed store, manifests, versions, check-out locks (docs/file-manager.md), `backup.py`
  (docs/server-setup.md), and `proposals.py`, proposed edits (docs/edits.md)
- `jobs/`: `queue.py` (leases and attempts), `results.py` (checks an extraction and publishes its cache), `status.py`
  (what people are told). Contract: docs/server-host-protocol.md
- `cache/`: renders `extraction.json` to Markdown and keeps the files (docs/cad-cache-format.md)
- `context/`: the read-only context tools (`tools.py`). They quote the cache's Markdown and work out nothing;
  `calculator.py` is the only arithmetic. `ContextTools(only=...)` limits them to some projects.
  `mcp.py` is the protocol for AI tools (docs/ai-tools.md); with redaction on it answers only in placeholders
- `documents/`: the text of documents beside the CAD. Each is read in a process of its own with limits (`child.py`);
  never open one, or import the libraries that do, in the server itself
- `portal/`: HTML pages
- the agent (docs/agent.md): `context/agent.py` runs the steps, `evidence.py` picks the facts, `checks.py` refuses an
  answer that is not in them, `questions.py` keeps questions in memory. `llm/desk.py` holds requests until a PC with a
  model fetches them (`api/model_routes.py`). Only code writes "not in cache" and does arithmetic

- `redaction/` (docs/redaction.md): `secrets.py` collects a version's names and numbers, `text.py` turns them into
  placeholders and back (`Table`, and `Restorer` for pieces), `messages.py` applies that to requests and streamed
  replies, `book.py` keeps the secrets of every released version, `gateway.py` talks to Anthropic,
  `documents.py` has the laptop's model check each document once. The route is
  `api/gateway_routes.py`. It sends only to `api.anthropic.com`; never take an address from a request. Never change
  thinking blocks or any field but text. Planned: the redacting model

Rules:
- Every route needs `@needs(Right...)`; without it the route is closed. Add its module to `ROUTERS` in
  `api/app.py`, and the access tests cover it by themselves.
- Assume that strangers on the internet can send any request. Get the visitor's address from `network_of`, never from a
  header, and test new pages behind the proxy (`tests/unit/server/test_outside.py`).
- Say no with `Refused`, in words that tell a designer what happened and what to do next.
- Never log an address, only its pattern: one-time links are in addresses.
- Never change a migration that has been merged. Add a new one.
- A version is visible only after every hash is verified and its release record is committed.
- Released versions never change.
- The renderer is a pure function: no LLM, clock or network. Every text from CAD goes through `escape` or `quoted` in
  `cache/text.py`, and never starts a line.
- The MCP endpoint and the agent use the same context tools. Do not write a second set. Only MCP offers
  `propose_edit`, the one that writes (decision 70)
- Redactor errors, timeouts and unparseable output all block the request. Never fall back to sending
  the original.
- Never log prompts, CAD values, the placeholder map, or what a host sends (steps and reasons can hold part names).
