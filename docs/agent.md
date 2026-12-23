# Plank's own agent

People who can sign in can type a question about a design on the portal's **Ask** page. A small language model on the
team's own computer answers it from the CAD cache, and ordinary code checks the answer before anybody sees it. It is
slower and weaker than a programmer's own Claude Code ([ai-tools.md](ai-tools.md)), but no CAD leaves the team's
computers. Results: [agent-results.md](agent-results.md).

## How a question is answered
**A motor's speed** comes from its file name, such as `435RPM` (`name_facts` in `config/convention.yaml`), because the
library's motors hold no parameter or iLogic rule with it. The ratio inside a motor's own gearbox is not in the CAD, so
Plank says that it is left out. The speed after the gears is calculated on request and never stands in `CAD.md`: beside
a library motor's readable speed it would give away a hidden ratio.

**Parts lists and counts need no model.** Code answers "What is the BOM of the drivetrain?" and "How many motors are in
the arm?" at once from the parts list on the assembly's page (`server/context/inventory.py`, decision 82), because the
model sees few rows and may not count. It does so only when it understands every word of the question. If a name fits
several assemblies it asks which. A count by name ("How many plates are in the arm?") lists the files whose names fit
and gives no total. Every other question goes this way:

1. **Code picks the facts.** The question's words are looked up in the design's newest cache with the same context
   tools that the MCP endpoint uses. At most 8 table rows or lines are kept, at most 4 of them from one table, and
   6,000 characters in all (`server/context/evidence.py`). Each fact is a row with its headings, such as
   `Name: ARM; Port: 5; Gear ratio: 6:1`, and its place, such as `CAD.md > Motors > Named motors`.
2. **The model chooses one step** and replies with one JSON object, whose form Ollama enforces (`agent.py`, `FORM`):
   - `answer`: one or two sentences and the numbers of the facts it used
   - `search`: other words to look for, if the facts do not fit
   - `calculate`: an expression with units. Plank's own calculator works it out; the model never does arithmetic
   - `not_in_cache`
3. **Code checks an answer** (`checks.py`). Every number with its unit must be in a fact the model named, and a ratio
   must be a ratio there. A count must be a fact that states it. Every file name must be in those facts. Every word of
   the question that matters, such as "steering", must be in them too, so the drive's ratio is not given for the
   steering. An answer that fails goes back to the model with the reason.
4. After 4 steps, or 2 rejected answers, the person gets "not in cache". That text is written by code, never by the
   model, and says which words of the question are found nowhere in the design.
5. **The page shows** the answer, then the facts it rests on, each with its place and the CAD version.

The model never sees Inventor, files or tools that change anything. Text from CAD is data in its rules, and the checks
do not depend on the model obeying them.

## Where the model runs
The model runs in [Ollama](https://ollama.com), or in llama.cpp's `llama-server` (decision 81), on a Windows PC that runs the worker (decision 48: for now the project
lead's laptop). The server never reaches that PC. Instead the worker asks the server for a question, holding the
request open for up to 5 seconds, and sends the reply back (`/api/host/model/...` in
[server-host-protocol.md](server-host-protocol.md)). Several PCs would share the questions by themselves: whichever is
free asks first. That is the whole "LLM pool".

Inventor has priority. Before the worker reads a design, it unloads the model, and the model is not used again until
the reading and checking are done. Inventor waits at most for the answer in progress.

### Setting it up on a PC
With llama.cpp (the laptop since 2026-12-20, decision 81):
1. `winget install ggml.llamacpp` (release b12858 or newer knows Inkling 2). Download a GGUF file of the model, such as
   `Inkling-2-Mini-UD-Q2_K_XL.gguf` (9.1 GB) from `unsloth/Inkling-2-Mini-GGUF` on Hugging Face.
2. In `config/host.local.yaml`: `model:` the file's path, `model_server: llama.cpp`,
   `model_address: http://127.0.0.1:8080`, `model_program:` the full path of `llama-server.exe` (a worker started by
   Windows may not find it by name), `model_arguments`, `model_answer_start` for a model that always reasons first, and
   `model_reply_seconds`. The laptop's values are in
   [agent-results.md](agent-results.md). Plank refuses a `model_address` that is not on the PC itself.
3. Restart the worker. It starts `llama-server` when the first question comes, which takes about 30 seconds, stops it
   before Inventor reads, and after 5 minutes without questions. Its output is in `data\host\logs\llama-server.log`.

With Ollama (the laptop until 2026-12-20):
1. Install Ollama, then `ollama pull qwen3.5-4b`. Ollama listens on `127.0.0.1:11434`, only on the PC itself.
2. In `config/host.local.yaml`: `model: qwen3.5-4b`.
3. Restart the worker (the scheduled task "Plank worker", or `python -m plank.host run`).

Going back from llama.cpp to Ollama takes only step 2 of the Ollama steps: remove the llama.cpp lines.

The portal's first page says whether a model is ready. Without one, the Ask page says that the model is away.

The same model also checks each document for secrets once, for the redacting gateway ([redaction.md](redaction.md)).
Those checks and Ask-page questions take turns.

## Limits
- Qwen in Ollama: about 4 GB of memory while a question is answered, and 5 minutes after the last one, and 10 to 40
  seconds a question on the laptop's processor. Inkling 2 Mini in llama.cpp (the laptop since 2026-12-20): about 11 GB,
  about 30 seconds to start, and 15 to 60 seconds a question ([agent-results.md](agent-results.md)).
- Each question stands alone: the agent does not remember the one before.
- Only the CAD cache. Documents are left out for now, because their text is long and the facts would not fit.
- Questions and answers are kept in the server's memory only, 20 for each person, and are lost when it restarts.
  Nothing about them is logged except times.
- One open question per person, 4 being answered at once, 20 waiting for a model at most. A question has 300 characters
  at most.
- People who signed in with a password only. An AI tool's token cannot use the page, so `ai_projects` still decides
  what reaches an outside model (decision 46).
- It answers what a table row says. It cannot reason over many rows, so "how many motors" works only where a row
  states the count.

## Evaluating it
`tests/evals/`: 25 `tune` questions that may be used to improve the agent, and 25 `final` ones that may not. They are
about an invented robot. Questions about real CAD stay in `data/`, outside git.

```
python tests/evals/run_agent.py tune
python tests/evals/run_agent.py final --save data/agent-final.json
python tests/evals/run_agent.py final --cad FOLDER --questions FILE.yaml   # a cache and questions of your own
```

Each answer is scored `right`, `missed` (no answer where the cache has one) or `WRONG` (an answer that is not right).
Record every run in [agent-results.md](agent-results.md). It needs Ollama with the model on the same PC.
