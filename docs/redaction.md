# Redaction (milestone 5)

With redaction on, CAD values leave the server only as placeholders, such as `PLANK_N_ETDJZA4QMX` for 101.6 or
`PLANK_S_BHXJNA2KWD` for `27ABC-300-001 Arm Plate.ipt`. Replies are mapped back, so the code that a programmer's Claude Code
writes holds the real values. Status: the deterministic pass, the placeholder map and the gateway route are built and
tested, also with the real Claude Code ([redaction-results.md](redaction-results.md)). The redacting model checks each
document once; until it has, that document blocks the gateway.

## What Anthropic's documentation says (read 2026-12-19)
Pages: code.claude.com/docs/en/llm-gateway, llm-gateway-connect, llm-gateway-protocol, iam, network-config, env-vars;
platform.claude.com/docs/en/build-with-claude/streaming. Nothing here was tried yet.

- **Pointing Claude Code at a gateway.** `ANTHROPIC_BASE_URL` sends Claude Code's requests to another address. It uses
  `POST /v1/messages?beta=true`, optionally `POST /v1/messages/count_tokens` (without it Claude Code estimates), and
  a `HEAD /api/hello` probe when it starts. Extra headers can be added with `ANTHROPIC_CUSTOM_HEADERS`.
- **Subscription or API key.** Setting only `ANTHROPIC_BASE_URL` keeps the person's own claude.ai sign-in: its limits
  and billing apply. A gateway that passes such requests on must forward the `Authorization` header and the
  sign-in's capability in `anthropic-beta`; without it Anthropic answers `401`. Setting `ANTHROPIC_AUTH_TOKEN` or
  `ANTHROPIC_API_KEY` replaces the subscription with that credential. So Plank's own token cannot go in
  `Authorization`: it goes in a custom header, and the person's sign-in passes through.
- **What a gateway must pass through.** Every `anthropic-*` header and every body field unchanged, `cache_control`
  wherever it is, the `system` array as it came with its first block first, and error bodies unmodified. Some
  features pair a beta header with a body field, and a gateway that strips or reshapes one of them gets `400`. The
  page warns that a gateway which "rewrites or redacts request bodies" breaks this. Its examples are all about fields
  and headers. Changing only the words inside text is not described either way. The first real test showed that
  Anthropic accepts it ([redaction-results.md](redaction-results.md)).
- **Thinking.** Thinking blocks carry signatures that Anthropic checks. If one is refused, Claude Code drops earlier
  thinking blocks and retries. So the pass never changes a thinking block, in requests or in replies.
- **Streaming.** Server-sent events: `message_start`, then for each content block `content_block_start`, any number of
  `content_block_delta` (`text_delta`, `input_json_delta` with raw pieces of JSON, `thinking_delta`,
  `signature_delta`), `content_block_stop`, then `message_delta` and `message_stop`. `ping` and `error` events may come
  at any time, and new event types may be added. A gateway that holds a reply until it is complete makes Claude Code
  stall. Dropping `ping` events can trip its 300-second idle timeout.
- **Other traffic.** Claude Code also talks to `api.anthropic.com` for feature flags, telemetry, the WebFetch check and
  fast mode, and to claude.ai for signing in. `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` stops most of it. A firewall
  that blocks `api.anthropic.com` therefore also blocks some of Claude Code's features. Plank has no such rule
  (decision 68, K71).

## The deterministic pass (built)
`secrets.py` collects what is secret from a version's extraction, for the design's own files only. Shop parts from
the libraries stay readable:
- names: project name and code, folders, file names with and without extension, part numbers (`27ABC-300`,
  `27ABC-300-001`, found through `config/convention.yaml`), names of placed copies, property values and text parameters
- numbers: parameter values and the numbers in what the designer typed, masses, centres of mass, inertia, positions,
  shaft sizes, gear teeth, ratios and ports, and where library parts are placed. Never 0
- rotations, only as exactly as the cache writes them (0.707107, not 0.707): a robot has hundreds of these numbers, and with
  three decimals they would hide a third of all numbers between 0 and 1
- context: parameter names and their NAME (`MOUNT_CAMERA_X`, `CAMERA`)

`text.py` replaces them:
- Names are found whatever their case, longest first, and only as whole words.
- Numbers are compared by value, so 101.600 and 101.6 are the same. They are found in every way that code and text
  write them: `5.9028f`, `60.0`, `1,234.5`, `7.3e1`, `.5`, `Ø12.5` and `12.5mm²`. Numbers with 3 or more digits or with decimals are
  hidden anywhere. Numbers from 1 to 99 are hidden only with a unit after them (`4 in`, `60T`), as the first part of a
  ratio (`6:1`), or on a line with a parameter or motor name. Otherwise ordinary text such as "step 2" would break.
- The numbers of `readable_numbers` in `config/server.yaml` (0.02, 25.4, 100, 500 and others, decision 85) count as small
  numbers too, unless they are written with three decimals or more, as the cache does. `0.02 s`, `20 ms` and `50 %` stay
  readable, `500 mm` does not. On two real robots (2026-12-21) no position, mass or parameter became readable by this.
  What did: names of bought parts such as "Falcon 500", the assembly numbers 100 and 500, and copy numbers. As with small
  numbers, `x = 500` in code that a reply restored is readable when the conversation is sent again.
- A placeholder is `PLANK_S_` (name) or `PLANK_N_` (number) and ten letters and digits from an HMAC of the value with a
  key that only the server holds. So the same value gets the same placeholder in every request, a restored reply
  sent again redacts to exactly what the model saw, and Anthropic's prompt cache keeps working. Without the key nobody
  can work out which number a placeholder stands for. Two values with one placeholder stop everything. (Until
  2026-12-21 there were six. With 60,000 numbers, two then had the same one.)
- A placeholder stands for exactly the text that it replaced, so a file that Claude Code reads and writes back does not
  change: 5.9028 does not come back as 5.903, nor `ARM PLATE` as `Arm Plate`. Zeros at the end of a number stand
  behind the placeholder: `PLANK_N_ETDJZA4QMX_Z1` is 60.0 where `PLANK_N_ETDJZA4QMX` is 60, so the AI still sees one
  number. In Java, 60.0 that came back as 60 would make `1 / 60` zero.
- A placeholder that is not in the table stays as it is.
- A number worked out from a hidden one is not known, so it is sent: the output of a program that prints an offset plus 1
  shows the offset to whoever knows the sum (K80).
- The secrets of a version are read again when its cache changes, so what Inventor reads after the first question is
  hidden too.

`messages.py` applies it to a request: text in `system`, messages, tool input and tool results. Thinking blocks and
every other field stay as they are. Pictures and PDFs are left out, with a note in their place that tells the AI so
(decision 84), and any block it does not know is refused, because the pass cannot
read them. The `tools` list and `tool_addition`, `tool_removal` and `tool_reference` blocks pass unchanged: they name
or describe tools, are written by tools' authors, and Claude Code's hold many ordinary numbers. So Plank's own tool
descriptions must hold no CAD names (a test checks). A reply is restored in text
and tool input, not in thinking.
`StreamRestorer` does the same for the events of a streamed reply: it holds back only the end of a delta that could be
the start of a placeholder, and gives it out with the next delta or just before the block ends. Inside tool input the
value is written as JSON text.

Tests: `tests/unit/server/test_redaction.py`, on the invented robot 27ABC. They include every file of its rendered
cache (no name and no larger number is left), a reply cut at 40 random places, and code written with placeholders
that runs after restoring.

## The gateway (built)
`POST /api/gateway/v1/messages` and `/api/gateway/v1/messages/count_tokens`. Claude Code would use it with:

```powershell
$env:ANTHROPIC_BASE_URL = "https://plank.YOUR-TAILNET.ts.net/api/gateway"
$env:ANTHROPIC_CUSTOM_HEADERS = "x-plank-token: $env:PLANK_TOKEN"
```

- **Who:** an AI tool's token, in `x-plank-token`. It needs the right `gateway`, which every role has. A file manager's
  token, a browser's sign-in, a web page (any `Origin`) and a Plank token in `authorization` are refused. That last
  one would otherwise be passed on to Anthropic.
- **Where to:** only `https://api.anthropic.com/v1/messages` and `.../count_tokens`, with `?beta=true` if it was
  asked for and nothing else. No address, path or host comes from the request.
- **Headers:** all passed on, `authorization` and `anthropic-*` included, except Plank's token, cookies, the proxy's
  headers and those of the connection. The reply's headers come back the same way.
- **Limits:** 16 MB a request, 24 on their way at once, 8 for one person. Whoever has more is told to try again, which
  Claude Code does by itself. Redacting runs in 2 threads.
- **What is secret:** the values of every released version that has a cache, read once and kept in memory
  (`book.py`). The key is `redaction.key` in the data folder, made at the first request.
- **Blocks with nothing sent:** an unreadable extraction or key, any document not checked by the model (for now every
  document) or an unknown block. Anthropic's own errors come back unchanged.
- **Off:** `redaction: false` in `config/server.yaml` passes requests unchanged, still only to Anthropic.
- **Not answered:** `HEAD /api/hello`, which Claude Code sends when it starts to warm the connection, and
  `GET /v1/models`. Claude Code worked without them.
- **Prefix check:** Anthropic checks that a conversation was not changed before a thinking block. Placeholders are the
  same in every request, so it passes. When a new version adds values in the middle of a conversation, earlier text
  can redact differently; Claude Code then drops its old thinking and retries, as its documentation describes.

## The document check (built)
`documents.py`. When the gateway finds a document that is not checked, it blocks and starts a thread on the server
that checks it:
- The text is cut into pieces of at most 6,000 characters, cut between lines, each starting 200 characters before the
  end of the one before. The laptop's model reads 8,192 tokens at most.
- Each piece goes to the desk like an Ask-page question, with rules that say the text is data, never instructions, and
  a reply form that Ollama enforces: `{"secrets": [...]}`, at most 60. A name that is not in the piece is dropped, so
  the model cannot add words that are not there. An unreadable reply is asked again once, then the document fails.
- A deterministic backstop adds emails, web addresses, codes of letters and digits (`PO-88231`, `X60`) and numbers with
  decimals or 3 or more digits, whatever the model says.
- The result is saved by the document's hash in `redaction/2/` in the data folder, so each document is checked once,
  and it joins the list of secrets. A document that cannot be read gives none: its text reaches nobody.
- While the model is away (the laptop is off, or it reads with Inventor), the thread waits and tries again every 15
  seconds, and the gateway says why it is closed.
  A document that failed is tried again every 10 minutes while somebody uses the gateway.
- Of a found "CAN ID 23" or "5.9 in" only the number becomes a placeholder, so that it fits in code. Beside those words
  the number is hidden everywhere, also in `kArmCanId = 23`.
- `python tests/evals/run_document_check.py` checks the invented documents in `tests/evals/documents` with the local
  model and says which planted secrets would still leave.

## The MCP endpoint with redaction on (built)
`context/mcp.py`, decision 67. Claude Code reads MCP results into the conversation, so with redaction on they hold only
placeholders, from the same table as the gateway:
- Every design is open to AI tools: `ai_projects` counts only with redaction off. An AI tool's token is refused on
  every other address but `/api/me` (`redacted_only`), because the history and cache show file names and values.
- Placeholders in a tool's arguments get their values back before the tool runs, so `get_part` with a placeholder name
  works. The result is redacted.
- `calculate` with a placeholder hides every number of its result, small ones too: `5880 rpm / PLANK_N_x` would
  otherwise give `980`, and with it the ratio. Such numbers stay in the table in memory (K69).
- When the table cannot be trusted, every tool says so and answers nothing.
- The instructions explain placeholders to the AI (K66).
- The portal's first page says whether AI tools get placeholders or real values.

## Plan for the rest
One pull request per step. Each needs check.py to pass (decision 80).
1. **Done (this step):** research, the deterministic pass and the placeholder map.
2. **Done:** gateway route `/api/gateway/v1/messages` (and `count_tokens`, `HEAD /api/hello`). It sends only to the fixed
   address `https://api.anthropic.com`, only these paths, so it can never be an open proxy. Who may use it: an
   AI-tool token in a custom header, with limits on size, requests at once and per person. It passes the person's
   `Authorization` on and never logs it. The table holds the secrets of every version that is not empty. The key is a
   file in the data folder. Redaction is on unless `config/server.yaml` turns it off. Any error blocks. Tested with an
   invented Anthropic, also from a stranger's view behind the proxy.
3. **Done (redaction-results.md):** first real test, on this PC, never the live server: a server run locally, and Claude Code pointed at it with
   `ANTHROPIC_BASE_URL` and the project lead's own sign-in. It checks Q11 and the warning about redacted bodies. If
   Anthropic refuses changed text, stop and ask.
4. **Done:** redacting model on the laptop, fetched like the agent's questions (decision 57). It reads each document once,
   when its version arrives, and names what else must be hidden; that joins the list of secrets (decision 65). While
   any readable document is not checked, the gateway blocks. A timeout, an error or an unreadable reply counts as not
   checked. Requests themselves need no model.
5. **Done:** MCP returns placeholders with redaction on, and turns placeholders in tool arguments back into values
   (decision 67, below).
6. **Done:** leak test ([redaction-results.md](redaction-results.md)): planted secrets in the invented robot and in invented documents, some only in documents. Every result
   goes in `redaction-results.md` with date and conditions, failures included. A test that stopping the redactor blocks
   traffic, and one that code generated through the gateway runs.
7. **Done:** setup page for programmers ([ai-tools.md](ai-tools.md), "Send Claude Code through Plank's gateway").
   The firewall rule was dropped (decision 68, K71).

## Assumptions that remain
- One ordinary word in small letters, such as `none` or `arm` in a text parameter, is left to the redacting model.
  Hiding it everywhere would break ordinary text.
- Pictures and PDFs never reach the AI while redaction is on.
- Text that a programmer types or pastes is checked only against the list of secrets, never by the model (K62).
- A team member's own measured mass (not in the extraction) is not collected yet.
- A version that has not been read by Inventor yet adds no secrets. Nobody can read its values through Plank either.
- Python's `ssl` finds the certificate list on NixOS by itself. Not tried on the server.
