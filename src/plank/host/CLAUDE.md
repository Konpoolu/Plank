# host

Worker on the Windows host. The only code that drives Inventor for the server.
It calls the server, never the reverse: docs/server-host-protocol.md.

- `extract/`: the worker. `worker.py` is the loop, `watchdog.py` ends a reading that takes too long, and only
  `child.py`, a process of its own, may start the reader. Its `__init__.py` lists the rest
- `inventor/`: `InventorReader` interface with COM and fake implementations
- `model.py`: asks the model on this PC for the server's agent and redactor, in Ollama (`LocalModel`) or in a
  llama-server that it starts itself (`LlamaCppModel`). `ModelHelper.paused()` unloads it while Inventor reads; keep
  every reading inside it (docs/agent.md)
- Edit jobs (milestone 6, docs/edits.md): `Worker._edit` and the child's action `edit`; `inventor/editing.py` sets
  the values. Only the proposal's files may change, and never a library file. Keep values out of the log

Use: `python -m plank.host sign-in`, then `run`, or `run --until-empty` for one batch (docs/host-setup.md). Without
Inventor: `run --fake-reader extraction.json`. Raise `EXTRACTOR_VERSION` when a change can alter what is read.

Inventor facts:
- **Use COM for everything** (decided 2026-12-15). Autodesk's Inventor MCP server is the backup, only if
  COM cannot read something we need. Do not write an MCP reader until that happens.
- This is not Plank's own MCP endpoint (`server/context`), which programmers' AI tools use.
- Run one job at a time.
- COM returns cm, radians and kg whatever the document's units are. Convert through
  `plank.shared.units`.
- `XYZMomentsOfInertia` gives xx, yy, zz, xy, yz, xz in kg·cm², about the centre of mass. xy, yz and xz are entries of
  the inertia matrix as they stand (minus the integral). Tested.
- A missing part reports a mass of 0 without an error. Look at `ReferenceMissing` before reading anything.
- Modal dialogs hang COM calls. Use silent mode, and give every job a time limit.
- Assemblies store absolute paths from other people's PCs. Files resolve only through the workspace
  layout and project file in docs/PLAN.md section 3.
- Tested facts, with exact API names, are in docs/inventor-test-results.md. Read it before writing
  reader code.
- `tests/inventor/probe_robot.py` is a working example of reading a robot through COM. Run it only on
  copies.
- `DesignProject.Activate(False)` makes a project active for this Inventor only. The person's own stays as it was.
- Edits (tested): `Save2(False)` saves only that file, and moves the old one into `OldVersions` beside it. Never send
  `OldVersions`. `SaveAs(name, True)` leaves the original's file alone, but Inventor keeps holding the original, still
  changed in memory.
- `HoleFeatures.AddDrilledByThroughAllExtent` gave no error and made no hole. Check a new shape's volume.
- iLogic's `AddRule`, and asking for iLogic's object a second time, hung with rules off in one probe and worked in
  another. Use the object that `_switch_off_rules` returned.
- Every reading gets a fresh Inventor, because its memory grows and one reading must not change the next.

Rules:
- After opening, compare every loaded file's path with the manifest. Fail the job on a mismatch,
  because duplicate names can load the wrong part silently.
- Extract only files the top assembly uses.
- Import `win32com` only inside `inventor/`, and only when used, so tests run on Linux.
- Open pushed files only as copies in the worker's own folder, with verified hashes, and close without saving. After
  reading, the hashes are checked again.
- Never give an LLM direct access to COM, iLogic or Autodesk's MCP tools. It may only propose typed
  operations.
- Keep automatic iLogic rules turned off; pushed files are untrusted. The reader activates iLogic, switches it off and
  reads that back before anything is opened.
- After a change in `inventor/`, run `python -m pytest -m inventor` on this PC. It starts its own Inventors.
- Never invent a missing value. Record `not extracted` with the reason.
- The fake reader is enough for most work. Say so if something was not tested in real Inventor.
