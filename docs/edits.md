# Edits and new parts (milestone 6)

The plan for milestone 6, written on 2026-12-19 before any of it was built. **Done when:** an approved change appears as
a proposed version, the original files' hashes are unchanged, and a rejected proposal leaves nothing behind
([PLAN.md](PLAN.md)). The project lead accepted every recommendation in section 4 on 2026-12-19 (decisions 69 to 73).

## 1. What Inventor does

### From Autodesk's documentation (2026-12-19), not yet tried on the host
| Step | API | What to watch |
|---|---|---|
| Set a user parameter | `ComponentDefinition.Parameters.UserParameters.Item(name).Expression = "12 mm"`, then `Document.Update()` | `Value` is in database units (cm, radians); an expression with its unit is converted by Inventor, as in a dialog. "Set may not be allowed on some parameter types" ([Parameter.Expression](https://help.autodesk.com/view/INVNTOR/2025/ENU/?guid=Parameter_Expression), [units](https://help.autodesk.com/cloudhelp/2021/ENU/Inventor-API/files/UOM_Overview.htm)) |
| Set an iProperty | `Document.PropertySets.Item("Design Tracking Properties").Item("Description").Value = text`. Custom ones are in `"Inventor User Defined Properties"` | Predefined properties need the right type of value ([document properties](https://help.autodesk.com/cloudhelp/2018/ENU/Inventor-API/files/DocumentProperties_Overview.htm)) |
| Suppress or unsuppress a feature | `PartFeature.Suppressed = True` or `False`, read and write on every feature ([getting started](https://help.autodesk.com/cloudhelp/2018/ENU/Inventor-API/files/GettingStarted.htm)) | Parts in an assembly use `ComponentOccurrence.Suppress`/`Unsuppress` instead |
| New part | `Documents.Add(kPartDocumentObject, template, False)`, a sketch on a work plane, `ExtrudeFeatures.CreateExtrudeDefinition`, `SetDistanceExtent`, `Add`. Holes: sketch points in an `ObjectCollection`, then `HoleFeatures.AddDrilledByThroughAllExtent(centres, "1 cm", kPositiveExtentDirection)` ([hole sample](https://help.autodesk.com/cloudhelp/2022/ENU/Inventor-API/files/HoleFeature_Sample.htm)) | The second argument is the hole's diameter as a string in the sample, although it is called a depth |
| Save the changed file only | `Document.Save2(False)`: False saves only this document. `Save2()` with no argument saves every changed dependent, and plain `Save` can show a dialog ([Save2](https://help.autodesk.com/cloudhelp/2024/ENU/Inventor-API/files/Document_Save2.htm)) | |
| Save a copy | `Document.SaveAs(name, True)` | The page says nothing about which file Inventor holds afterwards, or about references ([SaveAs](https://help.autodesk.com/cloudhelp/2025/ENU/Inventor-API/files/Document_SaveAs.htm)). The probe finds out |
| Old versions | Each save moves the previous file into `OldVersions`, as the project's "versions to keep" says, 1 by default ([backup files](https://help.autodesk.com/cloudhelp/2026/ENU/Inventor-Help/files/GUID-D81A080D-615D-4F6E-8AB0-65A0AF9CC778.htm)) | No API property for it was found. The worker must leave `OldVersions` out of what it sends |
| iLogic | Rules run by themselves when a parameter they use changes, and on events such as "Before Save Document". `RulesEnabled` controls both ([event triggers](https://help.autodesk.com/cloudhelp/2022/ENU/Inventor-iLogic/files/GUID-A5262025-BB42-4707-8BA0-C0ED830FF3BD.htm)) | The worker already switches rules off; a test showed that a rule on opening then does not run ([inventor-test-results.md](inventor-test-results.md)). Not tested yet: a rule on a parameter change |

### Already proved on the host
`tests/inventor/invented_robot.py`, which the Inventor tests run, already makes new parts through COM: `Documents.Add(PART,
"", False)` with the default template, rectangles and circles extruded with `CreateExtrudeDefinition` and
`SetDistanceExtent`, user parameters of every kind, the `Part Number` property, `SaveAs(name, False)` and
`ComponentOccurrence.Suppress`. So a block and a cylinder are known to work. Holes, setting an existing parameter,
`Save2(False)` and feature suppression are not.

### The probe
`tests/inventor/probe_edits.py FOLDER` tries each step on invented parts with the reader's settings. It ran on
2026-12-19 ([inventor-test-results.md](inventor-test-results.md), eighth test):
- Setting a number or text parameter, setting `Description` and suppressing a feature all worked, and `Save2(False)`
  changed only that file on disk, apart from the old copy it put in `OldVersions`.
- `SaveAs(name, True)` left the original alone.
- Holes gave no error and cut nothing. New parts are cut (decision 69), so this does not matter now.
- A rule that uses a parameter does not run when the worker changes it (2026-12-21), so what the rule sets would stay
  old. The worker refuses to change such a parameter and names the rule.

## 2. Design

### The key idea: the worker edits its own copy
The server stores each file's contents once, under its hash, and never changes them. The worker already downloads a
version into its own folder and opens those copies. An edit job does the same, changes the copy, saves it with
`Save2(False)` and sends the new bytes, which get a new hash. So the pushed files cannot change (rule 6) by construction:
nothing writes to the store's existing files, and no new name is needed. "Save a copy under a new name" is needed only for
a new part.

### Typed operations (`plank/shared/edits.py`, its own small pull request)
```json
{"op": "set_parameter", "file": "27ABC/27ABC-100-001 Block.ipt", "name": "PlateThickness", "value": "0.5", "unit": "in"}
{"op": "set_property",  "file": "27ABC/27ABC-100-001 Block.ipt", "name": "Description", "value": "Arm plate, thicker"}
```
Later, if the project lead keeps them (Q-A): `suppress_feature` and `unsuppress_feature` with `file` and `feature`;
`new_block`, `new_cylinder`, `new_plate` with a file name, sizes with units, and for a plate the hole centres and diameter.

A proposal is up to 10 operations on one released version of one design, with a short reason. The value is always a
plain number and a unit, or plain text, never an Inventor expression: an expression can name other parameters, and
Plank could not check it.

### Checks on the server, before anyone sees a proposal
- The design exists, the proposer may read it, and the base version is released and has been read (its `extraction.json`
  exists). An AI token only for projects that AI tools may read.
- The file is in the base version's manifest, in the design's own folder, not in `OldVersions`, and is a part or assembly
  that the top assembly uses. Library files are other projects, so they can never be named.
- `set_parameter`: the parameter exists in that file's extraction; the file has one model state (otherwise Inventor's
  edit scope decides which states change, so refuse for now); the unit is one Plank knows and of the same kind as the
  parameter; the number is finite, within a range from settings (lengths up to 10 m, for example), and a whole number
  where the convention says so (ports); text parameters get at most 100 printable characters; the value differs from the
  current one.
- `set_property`: only the properties Plank reads (`Part Number`, `Description`, `Stock Number`, `Vendor`), at most 255
  printable characters, no line breaks.
- At most 20 open proposals per person and 50 per design, and the server's usual 100 KB limit for what is sent.
- Values and text in an operation are data. The portal escapes them like all CAD text. MCP replies mark them as text
  from the proposal, never as instructions.

### Redaction
With redaction on, Claude Code sees placeholders. The MCP endpoint already turns placeholders in a tool's arguments back
into values before the tool runs ([redaction.md](redaction.md)). A proposal tool does the same, refuses a placeholder that
is not in the table, and its reply goes through the same redaction as every other reply, so a real value never goes back
to Anthropic. Operation values are never logged; logs name the proposal and the file only.

### States of a proposal
```
proposed --approve--> queued --worker--> ready --accept--> accepted (a new released version)
    |                    |                  |
    +--reject            +--fails           +--reject, or stale (Q-E)
```
- **proposed:** the checks passed. A person with the right to approve sees it in the portal. Nothing has run.
- **queued, applying:** after approval, an `edit` job waits on the Windows host's queue, one job at a time, like a reading,
  and inside `ModelHelper.paused()` so that it never runs beside the laptop's model (decision 48).
- **ready:** the worker applied the operations to its copy, read the values back, and sent the changed files. The server
  built the **proposed version**: the base manifest with those files replaced. It is a row in a new `proposals` table, not
  in `versions`, so no reader can pull it or see it in `CAD.md` (rule 7). Its files are in the store but belong to no
  released version, so the server's download check already refuses them.
- **accepted:** a designer accepts. In one transaction the server releases the proposed manifest as the next version, in
  the accepting designer's name, with the message "Proposal 7 by NAME: reason". The release queues its reading, as every
  push does. Designers pull it like any version.
- **rejected:** before or after the worker ran. Files that the proposal uploaded and that no released version uses are
  deleted. The row stays, with who rejected it and when, so the history is honest; nothing else is left.

### The edit job on the Windows host
1. Claim the job; download the base version and its libraries as for a reading, with hashes checked.
2. A fresh Inventor, silent, iLogic off (and checked again after opening), the worker's own project active.
3. Open each target file directly and hidden, not through the top assembly. Apply the operations in order, `Update()`,
   read each value back and compare, then `Save2(False)`. If Inventor can then no longer compute a feature, sketch,
   parameter, constraint or joint that it could before, the edit fails and nothing is saved.
4. Hash every file of the workspace again, `OldVersions` left out. Exactly the target files may have changed. Any other
   change, a library file above all, fails the job and nothing is sent.
5. Send each changed file with `PUT /api/host/jobs/{id}/files/{sha256}` (only while the lease holds, only as many files as
   the job has targets, with the size limit of a push), then the result: for each file the old and new hash and the values
   read back.

### Who may do what, and the addresses
| Address | Right | Who |
|---|---|---|
| `POST /api/projects/{project}/proposals` and the MCP tool `propose_edit` | `suggest` | designers and programmers; AI tokens only if Q-B says so |
| `GET /designs/{project}/proposals`, `/designs/{project}/proposals/{n}` | `read`, password session | everyone signed in to the portal |
| `POST /designs/{project}/proposals/{n}/approve`, `/accept`, `/reject` | `review`, password session | designers (Q-C) |
| `PUT /api/host/jobs/{id}/files/{sha256}`, `PUT /api/host/jobs/{id}/edit-result` | `host`, with the lease | the Windows host |

The rights `suggest` and `review` already exist in `server/api/accounts.py` and in the table of [accounts.md](accounts.md);
no route uses them yet. No token approves or accepts: that needs a person signed in with a password. Tests from a
stranger's view for every route: refused without a sign-in, with the wrong role, with an AI token, with a host token of
another job, and with a body that is too large.

### What has to change
- `jobs` is tied to a released version (`UNIQUE (project, number)`). A migration rebuilds it with a `type` and a
  `proposal` column, keeping one reading per version.
- New table `proposals`; new pages in the portal; the edit job in `host/edits/`; one MCP tool; the shared schema.
- The file manager needs no change: an accepted proposal is an ordinary version.

### Deploying it
Update the server and the Windows host's worker together: an older worker refuses edit jobs (K73). Copy the database
first, as [server-setup.md](server-setup.md) says under **Update**: older code cannot open it afterwards. Programmers
restart Claude Code to see the tool `propose_edit`.

Tried on a live server on 2026-12-20: one edit went from the portal through Inventor (40 s) to an accepted version, and one
was proposed by Claude Code with redaction on. Not tried live: rejecting a proposal after the worker made its files. The tests
cover it (`test_a_rejected_edit_leaves_nothing_behind`).

### What is built
- The server's part (2026-12-20): `server/files/proposals.py`, `server/api/proposal_routes.py`, the portal's
  `proposal_pages.py`, the host's two new requests, and migration 6. `tests/unit/server/test_proposals.py` plays the
  Windows host and checks the milestone's test: an approved edit becomes a version, the pushed files keep their
  hashes, and a rejected one leaves no files and no version.
- The worker's part (2026-12-20). It is not in a folder `host/edits/` as planned: an edit job is so like a reading that
  it reuses the worker's steps. `Worker._edit` downloads the version as for a reading, then the child process runs
  the action `edit` under the same watchdog and time limit, with `ModelHelper.paused()`. `inventor/editing.py` sets
  each value; `ComInventorReader.edit` opens each file hidden with rules off and saves it with `Save2(False)`.
  Afterwards the worker fails the job if a library file changed, or if the changed design files are not exactly the
  proposal's files. Only then does it send them, and the values read back. `OldVersions` is never sent: it is not in
  the manifest. Tests: `tests/unit/host/test_worker_edits.py` with a pretend Inventor, and
  `test_an_edit_changes_only_its_file_and_reads_back_what_inventor_holds` in `tests/inventor/test_inventor_real.py`.
- The MCP tool `propose_edit` (2026-12-20): one operation for each call, in `server/context/tools.py`, which calls
  `proposals.propose` in the caller's name. Tests: `tests/unit/server/test_mcp_proposals.py`, with redaction on.

## 3. Cost and order
Estimates for one person with Claude, from how long the earlier milestones took. Every operation needs the common part
first.

| Piece | Cost |
|---|---|
| Common part: schema, `proposals` table, job migration, checks, portal pages, edit job, sending files, stranger tests | about 2 days |
| `set_parameter` | half a day, with the host test |
| `set_property` | 2 hours on top of `set_parameter` |
| `propose_edit` over MCP, with placeholders | half a day |
| `suppress_feature`/`unsuppress_feature` | 1 day: the reader does not list features today, so the server cannot check that a name exists without a new extractor version and cache format. Suppressing one feature also suppresses those that depend on it |
| New parts | 1.5 days: file names that follow the convention, units of the template, material, and a new part is in no assembly, so Plank does not read it and `CAD.md` never shows it unless it is placed somewhere |
| The Ask page's own agent proposing | 1 day or more, and the small model would often get it wrong |

Pull requests, in order: (1) this plan and the probe; (2) the probe's results; (3) `shared/edits.py`; (4) server:
proposals, checks, pages, job type; (5) host: the edit job; (6) MCP tool. Each with its own report.

## 4. Questions for the project lead
**Q-A: which operations first?** I recommend `set_parameter` and `set_property` only, and cutting suppression and new
parts. Those two use everything the common part builds, and together cost about 3 days. Suppression needs a change to
the reader and the cache first. A new part is never shown in `CAD.md` until a designer places it, so it proves little for
its 1.5 days.

**Q-B: who proposes?** I recommend a person in the portal (a form on the proposals page) and Claude Code through MCP.
Claude Code proposing a typed operation is the case the plan was written for, and the gateway's placeholders are already
built. This needs one change: AI tokens get the right `suggest`, so they can propose but still not approve or accept.
Leave the Ask page's agent out: its small model is weak at this, and it costs a day or more.

**Q-C: who approves and who accepts?** I recommend: anyone with the designer role, for both steps, and the same person
may do both, also for their own proposal. A team of about ten cannot wait for a second designer, and the history names
everyone. Approval is still needed before Inventor runs, so that no AI tool or programmer can fill the Windows host's
queue.

**Q-D: how does an accepted proposal reach Inventor, and what about check-outs?** I recommend that accepting releases the
next version, which the file manager pulls like any other, and that accepting is refused while anyone has one of the
changed files checked out (as `restore` is today). The message says who, so they push or release first. Nobody can
download a proposed version's files before it is accepted (rule 7); a designer judges it by the values read back, and
can undo a mistake with `plank restore`.

**Q-E: a proposal made against an older version, after a newer push?** I recommend: it may still be accepted if none of
the files it changed were changed by the newer versions. The server then puts its files into the newest manifest. If one
was changed, it becomes **stale** and cannot be approved or accepted; a button proposes the same operations again on the newest
version, and they go through the checks and approval again.

## 5. Assumptions that remain
- A part's parameter change is saved in that part only. Assemblies that use it are not saved again, so parts that rest
  on it stay where they were until a designer opens the top assembly, updates, saves and pushes it. Tried on 2026-12-21: a
  lid on a plate made 20 mm thicker did not move. `CAD.md` then says that the assembly was saved without its last update. A derived part that depends on it is not updated
  until a designer opens it. The probe checks the first part; the second is not tested.
- Saving a file in Inventor 2027 that was saved by the same version changes nothing else in it. If a file was saved by an
  older Inventor, saving migrates it, which a designer would see as a much larger change. Only the same build is
  supported (Q3).
- Values read back by the worker are enough for a designer to judge a proposal without opening it.
- A rejected proposal's row is kept, without files, as history.
