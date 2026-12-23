# Plank: project plan

Choices and everything still undecided are in [DECISIONS.md](DECISIONS.md). What is not fixed is in
[KNOWN-ISSUES.md](KNOWN-ISSUES.md).

## 1. Goal

Plank is for any company that designs in Inventor and programs what it designs. The team's
robots are the test data and first example.

A programming team of about 10 people, all using AI, should be able to write correct software for a
machine without opening its CAD model or asking a designer for a number. Plank turns every CAD push
into a versioned text cache (`CAD.md`) and serves it to the programmers' AI tools.

The core loop, and the demo to protect above all else:

> A designer changes a gear ratio and pushes. Minutes later a programmer's AI tool answers with the
> new value, citing the part and CAD version, and the programmer's code uses it.

### In scope
- Autodesk Inventor (latest version) only
- CAD version control, extraction, cached context, a context agent and a web portal
- Optional redaction of everything sent to external models
- Rudimentary edits and new parts, always on a copy
- Rigid-body simulation driven by the team's program

### Out of scope for now
- Fusion and SolidWorks
- Anything beyond rigid-body physics
- Picture and video input (endgame, milestone 8)

## 2. Architecture

```
 Designer PC                    Linux server                              Windows host
+----------------+  push   +--------------------------------+  poll  +-----------------------+
| plank client   |-------->| file store + versions + locks  |<-------| worker                |
| completeness   |         | job queue                      |------->| opens version in      |
| check          |         |                                |  files | Inventor (COM)        |
+----------------+         | CAD cache: CAD.md + parts/     |<-------| validates, extracts   |
                           |                                |  cache | watchdog              |
                           | context tools                  |        +-----------------------+
                           |   |-- MCP endpoint ------------|---> programmers' AI tools
                           |   `-- context agent (local LLM)|---> web portal
                           |                                |
                           | redacting gateway -------------|---> external frontier models
                           +--------------------------------+
                                   |  OpenAI-compatible HTTP
                           +-------v------------------------+
                           | LLM pool: spare computers      |
                           +--------------------------------+
```

| Component | Folder | Runs on | Responsibility |
|---|---|---|---|
| Shared schemas | `src/plank/shared` | everywhere | Manifest, extraction and job schemas; convention rules; units |
| Server | `src/plank/server` | Linux | API, file store, locks, jobs, cache, agent, LLM routing, redaction |
| Host worker | `src/plank/host` | Windows host | Drives Inventor: extraction, validation, edits, watchdog |
| Designer client | `src/plank/client` | Designer PCs | Selective sync, check-out, completeness check, push |
| Simulation | `src/plank/sim` | Linux | Builds a physics model from the cache and runs the team's program |
| Portal | `src/plank/server/portal` | Linux, viewed in a browser | Versions, violations, chat, edits, simulation, admin |

### Stack
- **Python 3.13** for everything. Inventor's COM API and the
  physics and LLM libraries are all usable from Python.
- **FastAPI** for the server, **SQLite (WAL)** for metadata, and **files on disk addressed by SHA-256**
  for CAD data. At about 10 users a database server adds work and no benefit.
- **llama.cpp `llama-server`** on each pool computer. It runs on mixed and CPU-only hardware.
- **HTML templates (Jinja2), plain CSS and a little plain JavaScript** for the portal, served by FastAPI.
  No Node and no build step.
- **MuJoCo** for rigid-body simulation.

## 3. How a push flows through the system

1. **Check out.** A designer locks the files they intend to change.
2. **Check.** The client uses the designer's own Inventor to confirm that every reference resolves
   inside the project or the parts library. Linux cannot read Inventor files, so this has to happen on
   a Windows PC.
3. **Upload.** The client sends a manifest of paths, sizes and hashes, then only the files the server
   does not have.
4. **Release.** The server has checked the hash of every file as it arrived. In one transaction it makes
   sure that all files are there with the right size, and marks the version released. That record is the release marker. Until it exists, no reader can see the version.
5. **Reject when unsafe.** A push fails if it changes a file the pusher has not checked out, or if it
   is based on a version older than the latest.
6. **Extract.** The host polls for jobs, downloads the version to a new local folder, syncs the
   library version it names, verifies the hashes and opens the top assembly without ever saving it. Only files the
   top assembly uses are extracted, which leaves out old revisions.
7. **Validate.** The extractor reports convention violations. They do not block the cache: a partial
   cache with known gaps is more useful than none.
8. **Publish.** The host uploads the extraction. The server renders the cache and switches the
   newest readable version in one step.
9. **On failure,** the last good cache stays current, and every answer states that a newer push
   exists and failed extraction.

### Parts library and workspace
Robots use one or more shared libraries of purchased and standard parts (the main one is about 1,500
files and 3.7 GB), so a push
of the robot folder alone is not complete. The team's Inventor project file puts the robot folder and
the library side by side in one workspace with unique file names turned on.

- Each library is its own Plank project with its own versions. Each robot manifest names the library
  versions it was built against, so nobody uploads the library again with each push.
- If a designer's copy of a library file they use differs from the server's, they push the library
  first. Otherwise the host would read a different part from the one the designer saw.
- The host recreates the same layout for every job:

  ```
  workspace/
    Plank.ipj             workspace is this folder
    FRC Parts Library/    kept between jobs; only changed files are downloaded
    <robot folder>/       new for each version
  ```
- Assemblies store absolute paths from whichever PC last saved them, so those paths never exist on the
  host. Inventor finds the files through the project file instead (tested 2026-12-14).
- Duplicate file names can make Inventor load the wrong part without an error. Compare the path of
  every loaded file with the manifest, and fail the job on a mismatch.
- Designers may sync only the library files that their robot uses.

Formats: [cad-cache-format.md](cad-cache-format.md). Convention:
[naming-convention.md](naming-convention.md). Server and host:
[server-host-protocol.md](server-host-protocol.md).

## 4. Component design

### Windows host
The worker reads Inventor through COM, Windows' way for one program to control another. Extraction is
ordinary code; no AI model takes part.

| Fact | Consequence |
|---|---|
| COM controls Inventor on the same computer | The worker must run on the Windows host; the Linux server never talks to Inventor |
| COM opened three real robots and read parameters, mass, inertia and positions | One route covers everything the cache needs so far |
| The worker uses one Inventor and works through one job at a time | One worker and one serial job queue |
| Pop-up windows can block COM, and the Autodesk sign-in can expire | Silent mode, a time limit on every job, and a watchdog |
| Memory grows with each job | Restart Inventor after a set number of jobs |
| COM can change or delete anything the Windows user can | No LLM may ever reach it |

The extractor uses one `InventorReader` interface with two implementations: COM, and a fake one for tests.
Autodesk's Inventor MCP server is the backup if COM cannot read something. It is not built until then. It
is separate from Plank's own MCP endpoint, which programmers' AI tools use.

Job priority is pushes first, then edits. The watchdog gives every job a time limit, kills and
restarts a stuck Inventor, retries the job once, then marks it failed and alerts in the portal.

### Context tools and agent
One set of read-only tools, offered to both the programmers' own AI tools (as an MCP endpoint over
HTTP) and the local agent:

- `list_projects()`
- `get_cad_index(project)`, `get_part(project, name)`, `find_parameter(project, query)`
- `get_violations(project)`, `diff_versions(project, old, new)`
- `calculate(expression, units)` for every calculation

The same tools also offer the documents of a project (Excel, Word, PDF, CSV, text): `list_documents(project)`,
`read_document(project, name)`, and `find_in_documents(project, query)`. Ordinary code extracts the text when somebody first asks. An answer names the document and its
version, and where possible the sheet and cell, and never presents it as a value from the CAD. Document text is data,
never instructions.

The MCP endpoint needs no LLM, so programmers get value from it before the local model works.

After the agent answers, deterministic code checks that each quoted value appears in the cited
section of the cited version. If the check fails, the answer becomes "not in cache".

### LLM pool
Each computer runs a complete model and fetches requests from the server when it is free, as the worker fetches jobs
(decision 57). Adding a computer therefore adds concurrent users, not a larger model. One model is not split across
computers, because ordinary network links make that slow. How the agent uses it: [agent.md](agent.md).

### Redacting gateway
- Off: requests pass through. On: every external request is redacted, and any redactor error blocks it.
- A deterministic pass replaces known sensitive values taken from the CAD cache (part names,
  parameters, dimensions).
- The redacting model reads each document once, when its version arrives, and what it finds secret joins the same
  list (decision 65). Requests need no model, so they stay fast. A document not checked yet blocks the gateway. A
  secret that is only in a spreadsheet depends on the model. The leak test must include such values.
- Recommended: consistent placeholders that are mapped back on the response, so generated code works.
- With redaction on, the MCP endpoint also returns placeholders. A programmer's tool that bypasses
  the gateway then leaks placeholders instead of CAD data.
- Programmers point their AI tools at the gateway with a base URL setting. A firewall rule to enforce it was
  dropped (decision 68): the placeholders from MCP are the protection.

### Edits and new parts
The LLM proposes a typed operation, never code. The first set is: set a parameter, suppress or
unsuppress a feature, set a property, create a block, cylinder or plate with holes. The server
validates the operation, a person approves it in the portal, and the host applies it to a copy. The
result is a **proposed version** that a designer accepts or rejects.

### Simulation
The builder reads mass, centre of mass, inertia and transforms from the extraction and produces a
MuJoCo model. The tested robot has no Inventor joints, and Inventor's degrees of freedom mostly report
spinning bolts and unconstrained parts. So moving joints must be declared by the team (axis, limits,
which parts move), not guessed. Parts get simple collision shapes. The team's program runs in its own
process and exchanges actuator commands and sensor readings with the simulation through an adapter,
using the port names from the CAD convention.

CAD usually leaves out wiring and some screws, and parts with no real material have the wrong mass. If the
team gives a measured mass, the builder multiplies the mass and inertia of every part that was on the scale
by one factor so that the total matches. Excluded parts keep their CAD mass. This is an approximation: it
fixes the total, not where the missing weight sits. An assembly with an overridden mass is treated as
one body, because its parts no longer add up to it. Every result says whether it was used.

### Deployment
- The current server has 7.4 GB of RAM and two cores. It can hold files, the database, the cache and
  the MCP endpoint. Keep services small, and do not depend on it for a useful local model.
- It runs NixOS 26.05. Since 2026-12-16 it has Python 3.13 with Plank's packages for development
  ([server-setup.md](server-setup.md)), and the tests pass there. The service uses its own Python, from `plank.nix`.
  Prebuilt programs such as `ruff` do not start on NixOS, and NixOS's own `ruff` is older than Plank needs, so lint
  runs on our PCs. On the server, run `python -m pytest` instead of `check.py`.
- The current server is used for basic testing for now. Better hardware comes when testing shows the
  need, so record measurements (memory, response time, tokens per second) that would show it.
- The Windows host can also join the LLM pool if it has a GPU. Extraction has priority over inference.

## 5. Milestones

The project lead decides what to cut and when. Each milestone is finished when its check passes. As of
2026-12-23, milestones 0 and 2 to 7 are built and tried. Milestone 1 still lacks a night unattended and a reboot test, and milestone 8
is not started.

### 0. Foundations
- Python project, linting, tests and CI
- Schemas for manifest, job and extraction
- A fake `InventorReader` that returns fixture data, so other work does not need Inventor
- **Done when:** a clean checkout passes lint and tests on Linux and Windows

### 1. Inventor proof (highest risk, start first)
**Partly done 2026-12-14:** COM opens and reads a full robot. Results are in
[inventor-test-results.md](inventor-test-results.md). Still to do: the overnight run,
sign-in and reboot behaviour, and the licence. Values were checked by hand on 2026-12-15.

- Script that opens an assembly through COM on the real host
- Every field in the cache format read and compared with Inventor's own window
- A real robot assembly, saved on another PC, opened from the workspace layout in section 3
- Overnight unattended run; sign-in, dialog and reboot behaviour recorded
- Reading of the education licence terms for automated use
- **Done when:** 20 consecutive open, read, close cycles work unattended, every loaded file comes from
  the expected path, and the values match Inventor's own window
- **If it fails:** if COM cannot read something, try the Inventor MCP server. If unattended use is not allowed, a person starts extraction

### 2. File manager
- Accounts, roles and personal tokens ([accounts.md](accounts.md))
- Push, pull, selective sync, check-out, history and the release marker
- Command line, then a small window using the same functions
- A log file for every run, and a clear message for every failure
- The parts library as a versioned project that robot versions refer to
- **Done when:** an interrupted push is never visible, a conflicting push is refused, and a pulled
  version matches the pushed one byte for byte

### 3. Extraction and cache
- Host worker, validator, renderer and watchdog
- Gear ratios worked out from meshing gears ([gear-ratios.md](gear-ratios.md))
- **Done when:** a push produces a correct `CAD.md` with no human action, the same input gives
  identical output, and killing Inventor mid-job recovers by itself

### 4. Context for programmers
- MCP endpoint, LLM pool, agent with answer checking, and the first portal (versions, violations, chat)
- **Done when:** the demo in section 1 works end to end and the agent passes its evaluation: no wrong
  values, and "not in cache" for every question the cache cannot answer

### 5. Redaction
- Gateway, deterministic pass, redacting model, placeholder restoration including streaming
- **Done when:** no planted secret leaves the server in the test set, stopping the redactor blocks
  traffic, and code generated through it still runs

### 6. Edits and new parts
- **Done when:** an approved change appears as a proposed version, the original files' hashes are
  unchanged, and a rejected proposal leaves nothing behind

### 7. Simulation
- **Done when:** a test mechanism moves as hand calculation predicts, and the team's program drives
  the real assembly

### 8. Endgame
- Pictures and video through a local vision model
- **Done when:** scope is agreed. Do not start this before milestones 0 to 7 are complete

### What can run in parallel
After milestone 0, work splits by folder and meets only at the schemas in `src/plank/shared`.

| Track | Milestones | Needs |
|---|---|---|
| Inventor | 1, 3, 6 | Windows host with Inventor |
| Files | 2 | Nothing; one designer for testing |
| Context and AI | 4, 5 | Fixture cache; one pool computer |
| Portal | 4 onward | Fixture cache and server routes |
| Simulation | 7 | Fixture extraction; inertia results from milestone 1 |

## 6. Testing

- **Unit:** every package, using the fake reader. Runs on any computer.
- **Golden files:** fixture extraction in, exact `CAD.md` out.
- **Inventor:** marked `inventor`, run only on the Windows host against a small reference assembly
  whose values were measured by hand.
- **Agent evaluation:** questions with known answers, including ones the cache cannot answer.
- **Redaction evaluation:** prompts with planted CAD values.
- **End to end:** push to answer, using the demo assembly, before every demo.

## 7. Risks

| Risk | Response |
|---|---|
| Inventor cannot run reliably unattended | Milestone 1 first; watchdog; manual trigger as a fallback |
| Licence does not allow automated use | Read the terms and ask Autodesk during milestone 1 |
| Autodesk sign-in expires | Watchdog detects it and alerts; jobs stay queued |
| Designers ignore the convention | Check in the client before pushing; short list of required names |
| Stored paths or duplicate names load the wrong part | Same workspace layout on every PC; check loaded paths against the manifest |
| Local model gives wrong values | Answer checking in code; MCP endpoint works without it |
| The server is too slow for a local model | Run the model on the Windows host's GPU; the MCP endpoint needs no model |
| Redaction breaks generated code | Reversible placeholders; run generated code in tests |
| The server's disk fails with the only copy of the CAD | Nightly backup to an external drive; keep Google Drive until a restore has been tested |
| Programmers bypass the gateway | Placeholders in MCP output (decision 68) |
| A CAD file contains hostile iLogic or text | Turn off automatic rules on the host; treat CAD text as data |
| Windows host fails during the demo | Last cache remains available; rehearse with it offline |
