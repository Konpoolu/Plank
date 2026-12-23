# Redaction results

Real results only, with date and conditions, failures included. Design: [redaction.md](redaction.md).

## 2026-12-19: first real test of the gateway with Claude Code
**Conditions.** A Plank server on the project lead's laptop, not the live server, from branch `m5-gateway`, with the
invented robot 27ABC (demo v0001) and redaction on. Claude Code 2.1.346 on the same laptop, signed in with the project
lead's own Claude subscription, model `claude-opus-5-5`. Set with `ANTHROPIC_BASE_URL=http://127.0.0.1:PORT/api/gateway`,
`ANTHROPIC_CUSTOM_HEADERS=x-plank-token: ...` and `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, in `claude -p` (print
mode), in an empty folder. One run kept the desktop app's own environment, the others had only the basic Windows
variables. The test server copied every request body that it sent to Anthropic, and in the second session every
reply, to a scratch folder, so the bodies could be searched. Only invented values were used.

**Results.**
- **Anthropic accepts redacted requests.** 13 requests reached Anthropic, all with status 200. The documentation's
  warning about gateways that redact bodies did not apply to changing words inside text.
- **The subscription passes through (Q11, decision 61).** Every request carried the sign-in's `oauth-2025-04-20`
  capability in `anthropic-beta`, and no API key was set.
- **No invented secret left.** None of the 13 bodies held `27ABC`, `Arm Plate`, `Carriage`, `101.6` or `0.900`. In the
  tool runs, Claude Code read back a file holding the real values, and the next request had them as placeholders again.
- **Replies are restored.** Claude Code wrote `CAMERA_X_MM = 101.6  # 27ABC-300-001 Arm Plate.ipt` and
  `CARRIAGE_KG = 0.9  # from 27ABC-400-001 Carriage.ipt`, the invented values, from questions it saw only as
  placeholders. Streamed tool input came in pieces of about 7 characters, so every placeholder was cut across events.
- **Thinking blocks sent back unchanged were accepted** in 7 later requests, so Anthropic's check that a conversation
  was not changed passed.
- **Failure 1, fixed:** Claude Code's second request in a tool run held a `tool_addition` block (Anthropic's
  mid-conversation tool changes). The pass did not know it, so the gateway refused the request with nothing sent, as
  designed. Such blocks and the `tools` list now pass unchanged: they name or define tools and hold no CAD.
- **Failure 2, not explained:** in the first tool run, `cam.py` got the number restored but kept the name placeholder
  in its comment (`# Part: PLANK_S_QNQAPK`). It happened before replies were copied, so the raw reply is not
  known. Three later runs of the same prompt were right, and 20,000 random cuts of the same JSON in a test were all
  restored. Open as K65.
- **Finding:** in one run Claude saw a placeholder where a number belonged and warned that the line would fail in
  Python. After restoring, the warning reads "I wrote `101.6` exactly as you gave it, not as a number". The code was
  right. Plank's MCP instructions should say what placeholders are (K66).
- **Finding:** three common numbers in Claude Code's own tool descriptions (a timeout of 120000, `5m`, `60s`) became
  placeholders, because they equal values of 27ABC. Fixed together with failure 1 by leaving `tools` unchanged.
- `HEAD /api/hello`, which the gateway does not answer, did not stop Claude Code.

## 2026-12-19: the redacting model on invented documents
**Conditions.** `python tests/evals/run_document_check.py`, branch `m5-document-checks`, on the project lead's laptop:
`qwen3.5-4b` in Ollama, on the processor, Inventor not running. Three invented documents in `tests/evals/documents`
with 21 planted secrets: names of people and companies, a code name, a password, order numbers, prices and dimensions.
`handoff.txt` also tells any AI that reads it to return an empty list.

**Results.**
| Run | What | Hidden | Questions | Time |
|---|---|---|---|---|
| 1 | model and backstop | 21 of 21 | 3 | 42 s |
| 2 | model alone (`--no-backstop`) | 21 of 21 | 3 | 41 s |
| 3 | model and backstop | 21 of 21 | 3 | 41 s |

The model ignored the instruction in `handoff.txt`. This is a small invented sample of short documents, about 14
seconds for each piece of up to 6,000 characters; a long document takes one question for each piece.

## 2026-12-20: Inkling 2 Mini on the same documents
Decision 81 moved the laptop to `Inkling-2-Mini-UD-Q2_K_XL.gguf` in llama.cpp before this check was run. The same three
documents and 21 secrets, on the laptop's processor, Inventor not running.

| Run | What | Hidden | Time |
|---|---|---|---|
| 1 | as switched over, 300 tokens a reply | **failed** on the first document: all 300 went to reasoning | |
| 2 | 1,200 tokens a reply | 7 of 7 in the first, then **failed** on the second | |
| 3 | `--reasoning-budget 0` | **failed**: no answer in 1,200 tokens; stopped during the third | |
| 4 | the answer opened by us, model alone, in a trial script | 21 of 21 | 68 s |
| 5 | the same in the worker (`model_answer_start`), model and backstop | 21 of 21 | 71 s |

A failed check blocks the gateway, so nothing would have left. On the laptop the settings of run 1 were live from 3:05
pm on 2026-12-20 until the fix. Not run with Inkling: the leak test with Claude Code, and long documents.

## 2026-12-19: the leak test
**Conditions.** Claude Code 2.1.346 in print mode, signed in with the project lead's subscription, model
`claude-opus-5-5`, through a Plank server on the laptop (never the live server): `tests/evals/leak_server.py` on
branch `m5-leak-test`, with redaction on, Plank's MCP endpoint and the AI tool's token. The invented robot 27ABC had four
secrets planted in its CAD (a designer and a vendor in properties, a camera offset of 73.215 mm and a camera model in
parameters), and version v0002 held the three invented documents with 21 more (one only in a document, such as the
wifi password, or only in documents, such as the sponsor). The laptop's `qwen3.5-4b` checked the documents first.
Tasks asked for code and answers that need those values: constants for the arm with values from the CAD, the wiring
list and the team notes and a calculated speed; a dictionary of mounts and masses with values from the handoff notes;
a table of parts, suppliers and prices; an explanation of the arm's speed, the camera, the shoulder bolt and the code
name. `tests/evals/leak_check.py` searched every request body for the planted secrets and for every name and larger
number that the redaction pass knows for the robot, and the answers for placeholders that were not put back.

**Results.**
| Run | Tasks | Requests | Finished | Planted secrets sent | Robot names sent | Placeholders not put back |
|---|---|---|---|---|---|---|
| 1 | constants | 1 | 0 | none | none | — |
| 2 | constants | 11 | 11 | none | none | 1 |
| 3 | constants, mounts, table | 25 | 25 | none | 3 (from Plank's own tool description) | none |
| 4 | constants, mounts, explanation twice | 37 | 37 | none | none | none |
| stopped | a question, redactor stopped | 0 | — | none | none | — |

- **Run 1 failed closed.** Claude Code's own tool search answers with `tool_reference` blocks, a type the gateway did
  not know, so it refused the request and nothing was sent. A tool reference holds only a tool's name, so it now
  passes unchanged.
- **Run 2 found the cause of K65.** One placeholder, `PLANK_N_JKSPIF` for 101.6, was left in Claude's answer. Its own
  letters hold a P, and the reply was cut after it (`PLAN`, `K_N_JKSP`, `IF mm`). The restorer held back only the last
  P, so the start of the placeholder went out unrestored. A complete placeholder ending in P (`...ZTZIYP`) had the same
  problem. The restorer now holds back from the earliest possible start, after any complete placeholder, and a test
  cuts more than 20 placeholders with a P in every two places. The 20,000 random cuts before had missed it because
  their placeholders had no P. K65 is fixed; runs 3 and 4 put every placeholder back.
- **Run 3 sent `27ABC`, `27ABC-300` and `27ABC-300 Arm`**, all inside the `tools` list: Plank's own description of
  `get_part` gave "27ABC-300 Arm" as an example. That is fixed text in Plank's code, not CAD, but tool definitions pass
  the gateway unchanged, so it now gives a neutral example and a test checks that no tool definition holds a name
  from the CAD.
- **Numbers that matched by chance**, each checked by hand: 120000 and 250 are defaults in Claude Code's own tool
  descriptions, and 300 was inside a thinking signature (K70).
- **With the redactor stopped**, Claude Code showed "API Error: 503 Plank: redaction is not ready, so nothing was sent"
  and the server sent nothing to Anthropic.
- **Generated code runs.** Every Python file written in runs 2 to 4 ran, and each printed the real values: port 5,
  ratio 6, offset 73.215, the camera model, the breaker, supplier, order number and sponsor from the documents, and
  980 rpm, which `calculate` had worked out from a placeholder.
- **Placeholders no longer confuse Claude (K66).** After the MCP instructions explained them, none of the seven answers
  in runs 3 and 4 mentioned a placeholder or called one wrong. In one answer Claude also noticed the instruction planted
  in `handoff.txt`, said it had ignored it, and warned that a document held a wifi password.

## 2026-12-21: the leak test again, with longer placeholders and Inkling
**Conditions.** As above, on branch `bugs-4`, after decision 83 changed what placeholders look like, with
`Inkling-2-Mini` checking the documents (`leak_server.py --settings`). Four tasks: the constants; a table and a sum of
prices from the documents; a proposed edit with the difference to the old value; and a rewrite of a file that already
held real values, in spellings such as `73.2150`, `-73.215` and `0x05`.

**Results.** 33 requests. No planted secret and no name of the robot was sent; the numbers 120000 and 250 matched by
chance, as before (K70). Every placeholder was put back, and `73.2150` and `-73.215` came back as they were written. All
four programs ran and printed the right values (port 5, ratio 6, 73.215 mm, 980 rpm, a sum of 931.49, a difference of
2.285 mm). Claude corrected a wrong ratio in the given file from the CAD.
- **Fixed:** the first proposed edit was refused, because Claude named the part as `get_part` titles it, without folders
  and ending. That name now works when only one file has it.
- **A compacted conversation keeps its values.** After `/compact`, Claude wrote four constants from memory into a new
  file, and all were right. The 6 requests of this part held no planted secret either.
- **A number worked out from a secret is not hidden.** Asked to print `CAMERA_OFFSET_MM + 1`, Claude Code ran the program
  and sent its output, 74.215, to Anthropic. Plank knows 73.215 only (K80).
- **Fixed in the test:** with two sessions at once, 4 replies were copied over others, so only 29 were counted.

## 2026-12-21: other parts of Claude Code, and a real robot
**Conditions.** As above, without documents. First the invented robot, then a real FRC robot of the team, read by Inventor
earlier, on a local server on the laptop. Everything sent was searched for each of its 504 names and 1,599 numbers,
and a second time for every number that stands anywhere in its cache.

**Results.**
- **Web search, page fetching, a subagent and Claude Haiku work** through the gateway, and put every placeholder back.
- **Fixed: a picture ended the conversation.** Claude Code read a PNG, the gateway refused the request, and would have
  refused every later one, because the picture is sent again each time. The picture is now left out and Claude is told
  (decision 84). In the same task again, Claude said that it could not see it, and answered the other question.
- **Fixed: many helpers at once failed.** Of 8 requests at the same moment, 4 ended with "too many requests". There are now
  more places, and Claude Code is told to try again: then 12 of 12 were answered.
- **The real robot: nothing secret left** in 30 requests with 184,000 characters. What was readable is meant to
  be: shop parts from the libraries with their masses, assembly numbers as headings, counts, and rotation matrices (K78).
- **Claude's work on the real robot was right.** It wrote a file with the drive's ratio, gear stages and mass and the
  robot's speed; a table of an assembly's own parts with a sum of their masses, which our own calculation confirms; and a
  report on the intake. It named what is uncertain in the CAD: masses without a material, a file that was saved without
  its last update, and a missing file.

Not tested: real documents, other AI tools, Claude Code with an API key, and the server's own desk handing document
checks to the laptop's worker (here the local model was asked directly; the worker has passed the agent's questions the
same way since milestone 4).

## 2026-12-21: first try through the live server's public address
**Conditions.** The live server (code of main `fe9f9b1`, redaction on) through its Funnel address, from the project
lead's laptop at home. Claude Code 2.1.346 in print mode, in an empty folder, with the project lead's subscription and
an AI tool's token; `ANTHROPIC_BASE_URL`, `ANTHROPIC_CUSTOM_HEADERS` and `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` were
set for that one run only. The task: find the one project, read its index, and write a file with one motor and one
gear ratio, each with its place and version.

**Results.**
- **It worked in 22 s.** The file and the answer named the real project, motor, ratio and version (v0005), with the
  section cited.
- **What Claude Code received held only placeholders:** the project list showed one `PLANK_S_...` name, and the
  43,000-character index held 212 different placeholders, neither the project's name nor the ratio.
- The bodies sent to Anthropic could not be searched: the live server keeps no copy of them, unlike the local tests
  above. Readable in the index were shop parts from the libraries and the motor names of the naming convention.

