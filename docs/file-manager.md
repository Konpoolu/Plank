# File manager

How designers push and pull versions, and why it is safe. Accounts are in [accounts.md](accounts.md).

## Words
- **Project**: a design (with a top assembly) or a parts library. Each has its own folder in the workspace and its
  own versions, `v0001`, `v0002` and so on.
- **Version**: the complete list of a project's files at one moment, called the manifest, with who released it, when,
  from which earlier version, and a message.
- **Released**: the version has its release record. Before that, nobody can see it.

## How the server keeps files
- Contents are stored once, under their SHA-256 hash: `files/ab/ab12...`. Two versions that share a file share its
  contents, so a new version costs only what changed.
- An upload goes to a temporary file. The server hashes it, compares the hash, and only then gives it its final name.
  It uses its own hash and size, never the client's.
- Uploads are written to disk in pieces of about 1 MB, so memory does not depend on file size.
- Released versions cannot be changed or deleted: the database itself refuses.

## One push
1. The client sends the manifest to `POST /api/projects/{project}/check`. The server refuses what could not be
   released, before anything is uploaded, or answers with the hashes it lacks.
2. The client sends those files to `PUT /api/files/{sha256}`.
3. The client sends the manifest to `POST /api/projects/{project}/versions`. In one transaction the server checks
   everything again, then writes the release record.

| If it stops | Result |
|---|---|
| During an upload | The temporary file is deleted. Files that had arrived stay stored, but invisible |
| Between uploads and release | Nothing is visible. Run again, and only the missing files are sent |
| During the release | SQLite undoes the whole transaction |
| After the release, before the reply arrives | The client sends the same push again and gets the same version back |

**Two pushes from the same version:** SQLite lets one transaction write at a time. The second one finds a newer
version than its base and is refused.

**Extraction:** releasing a design also queues its extraction, in the same transaction (`_start_job` in
`src/plank/server/files/versions.py`), so neither exists without the other.

## Who can see what
Everyone who signs in can read the list of projects, the history and the manifests (names, sizes and hashes). Only
designers and admins can download contents, and only contents that belong to a released version.

A project that got a wrong name before its first version can be deleted on the server:
`sudo plank-server delete-project NAME`. One with a version cannot, because versions are never lost.

## On a designer's PC
Install Plank with `install\Install Plank for designers.cmd`, or `python -m pip install ".[client]"` in a Python of your
own. Make a token of the kind "File manager" on the server's Tokens
page, then, in the folder that holds the project folders:

| Command | What it does |
|---|---|
| `plank sign-in SERVER` | Connect this PC. Asks for the token |
| `plank projects` | Projects on the server |
| `plank create NAME "FOLDER"` | Make a folder a new project, on this PC only until its first push. Add `--library` for a parts library |
| `plank libraries NAME --add LIBRARY` | Say which parts libraries a design uses. `--remove` takes one away |
| `plank status` | What changed here, and whether someone released a newer version |
| `plank pull NAME` | Get the newest version. `--version v0003` gets another, `--only PATH` limits what is downloaded, `--also PATH` adds to that |
| `plank push -m "what changed"` | Check the design in Inventor, then release the changes as a new version |
| `plank history` | The versions, newest first |
| `plank discard --file PATH` | Put a file back as it was. A copy of the change is saved first |

Plank writes only these things besides the CAD itself:
- `.plank` in the workspace: which version each project came from, and unfinished downloads. No project is inside it.
- `Plank.ipj` in the workspace, if it has no Inventor project file (see below).
- `%LOCALAPPDATA%\Plank`: the token, the window's settings, and a log for each of the last 30 commands.
- `Documents\Plank saved copies`: a designer's own files that a pull or discard replaced.

## The window
`plank window`, or `plank-window` without a console, opens a window with the same functions.

- **Left:** every project on the server ("On Plank"), then the folders of the CAD folder that are no project yet ("Only
  on this PC"). "Add folder to Plank" makes the chosen folder a project. The
  server and the team see it after its first push. An empty project with no folder here is not listed.
- **Right:** the chosen project, how it is and what to do next, with Pull, Push, History and Libraries. Below are its files, with
  Reserve, Release and Undo my changes for the chosen ones.
- **Settings:** what is set up once: the sign-in, the CAD folder and the logs. Plank asks for the first two by itself
  when they are missing.

Every button explains itself when the mouse rests on it, and says why when it is grey. Pull and Push stay on when nothing
seems new, because files may have changed since Plank last looked. At first the window shows a project that is on this
PC, and never one that is not.

The window and the server say "reserve" and "release" where the command line says `check-out` and `undo-check-out`, and "CAD folder"
for the workspace. If the folder chosen as CAD folder has Inventor files directly in it, it is probably one project, so
Plank suggests the folder above it.

The questions are the same as on the command line, and it offers to pull a library that a design needs. Work runs beside
the window, with progress and a Stop button. Only the command line can limit what is downloaded (`--only`).

**Libraries** shows every parts library on Plank, which ones the chosen design uses, and the versions. A click on a line
adds or removes one. It counts only after the next push, which works even if no file changed; until then the window says
what you added or removed. If this PC does not have a library you add, Plank offers to pull it, because a push needs it
here. If you remove one that the design still uses, Inventor's check adds it again during the push. A parts library has
no libraries itself, so the button is grey for one.

## One pull
Plank compares three lists of files: the version this PC last had, the files on the PC now, and the version wanted.

| On this PC | In the new version | Result |
|---|---|---|
| Not changed | Changed, new or deleted | Updated without asking |
| Changed | Not changed | Left alone |
| Changed | Changed or deleted | Plank asks: keep mine, or take theirs and save mine |

Everything is downloaded and checked first. Then Plank makes sure that no file to be replaced is open in another program,
marked read-only or changed since it looked, and only then replaces files, each in one step. It looks once more right
before each one, and stops if it was saved meanwhile. Inventor does not lock the files it has
open, so Plank asks it. Otherwise the designer's next save would put the old file back over a colleague's work. If replacing is
interrupted, run the pull again: files that already match are left alone.

A file counts as unchanged while its size and time stay the same, so only new and changed files are read again.

**If a project's folder is gone** from the workspace, because it was renamed, moved or deleted, Plank refuses to push.
Otherwise every file would count as deleted, and the push could delete them for everyone. Put the folder back under its
name, or pull to download it again.

## Check-out
CAD files cannot be merged, so a designer reserves a file before changing it. `plank check-out --file PATH` takes a
file or a folder; `plank undo-check-out` gives it back.

- Only one person can have a file checked out, and only from its newest version.
- The server refuses a push that changes or deletes a file the pusher has not checked out. New files need no check-out.
- Before a push, Plank lists such files and asks. Included files are checked out then and there. Files left out stay
  changed on the PC, and the version keeps the server's copy.
- A push ends the check-out of the files it changed. Other check-outs stay.
- An admin can release anyone's check-out on the server's page "Checked-out files". No work is lost: the other
  designer keeps their copy, and has to check the file out again before pushing it.
- Files in Inventor's `OldVersions` folders are pushed and pulled, but never need a check-out, because Inventor adds and
  deletes copies there by itself (`no_check_out_folders` in `config/convention.yaml`).

## File types
A project may hold any type of file: CAD, Excel, Word, PDF, pictures, video, code. All are treated alike. Plank skips
only what `ignore_folders` and `ignore_files` in `config/convention.yaml` name: `.cachecad`, locks, temporary files and
backups (`*.lck`, `~*`, `*.tmp`, `*.bak`).

## Parts libraries
A library is a project of its own, pushed and pulled like any other. A design names the libraries it uses, and each
version of the design names the exact version of each library. The library files are not sent again.

Before a push of a design, Plank looks at each library it uses and stops if:
- the designer changed a library file that the design uses (any file, with `--no-check`). The library is pushed first, because nobody else has that change.
- this PC has an older version of the library than the design was built with. Otherwise a designer who forgot to pull it
  would move the design back to old parts without noticing.

If you added or removed a library and have not pushed that yet, a pull keeps your choice and also brings the libraries
that others added.

After a pull, Plank says which library versions the design was built with if this PC has others. It does not pull them by
itself, because a library can be several GB.

## Check for missing files before a push
Only Inventor can say which files a design uses, so `plank push` starts an Inventor of its own, out of sight, opens the
top assembly, walks through every part that is not suppressed, and closes it without saving. It opens what is saved on
disk, so Plank first asks the designer's own Inventor which files have changes that are not saved, and lists those of the
workspace. That is only a warning, because Inventor also marks files that it updated by itself.

| What an active part uses | Result |
|---|---|
| A file that Inventor cannot find | The push stops. Plank names files with the same name, but never swaps them |
| A file outside the project and its libraries | The push stops |
| A file of the project that is left out of this push | The push stops |
| A library file that is new or changed here | The push stops until the library is pushed. Unused ones do not matter |
| A library that the design did not name yet | Plank adds it and says so |
| A file name that breaks the convention | A warning |

After a pull into a workspace without an Inventor project, as on a new PC, Plank makes one too, which takes Inventor about
as long as it needs to start.

The Inventor project (`.ipj`) is the one in the workspace folder. If there are several, it is the one the designer has
active. If there is none, as on a new PC, Plank makes `Plank.ipj` there and asks the designer to make it active in Inventor. Plank puts the designer's active project back afterwards. After a Stop while Inventor is still starting, that
Inventor closes by itself, within two minutes as measured on 2026-12-21; until then a pull says that Inventor is running. Rules in the files (iLogic) are switched off in the Inventor that checks, never in the designer's own. The check stops after 10 minutes.

Without Inventor, or when the team decides that a missing file does not matter, use `--no-check`. The history then says
"not checked for missing files". Parts libraries have no top assembly, so they are not checked.

## Getting only some files
`plank pull NAME --only "Electronics/Motors"` gets one folder or file, and Plank remembers the choice. Files that were
never downloaded are not deletions: the next version keeps them. `--everything` ends the limit. Choosing fewer files does
not delete those already here; they can be deleted by hand, and that is not a deletion in the project either.

## Restoring an old version
`plank restore --version v0003` releases the files of v0003 again as a new version. Old versions never change, so the
mistake stays in the history too. It is refused if it would change a file that someone else has checked out.
