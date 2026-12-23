# client

The file manager designers use: selective sync, check-out, push, pull and history. Command line
first, then a small window on top of the same functions.

- `cli.py`: the commands; asks and prints. Everything below it neither prints nor asks
- `status.py`, `pull.py`, `push.py`: the work. `plan_pull` decides, `run_pull` acts (docs/file-manager.md)
- `libraries.py`: which library versions a design uses, and the checks on them before a push
- `inventor/`: `reader.py` runs in a process of its own, because COM calls can hang. It asks with `_ask`, which is
  three times as fast as pywin32's usual way
- `references.py`: decides what the reader's answer means for a push
- `workspace.py`: the notes in `.plank`, and finding and hashing files
- `window/`: `main.py` the window, `dialogs.py` the questions, `tips.py` the explanations on buttons, `work.py` runs one
  operation in a second thread. A new button needs a text in `HELP`, and a reason in `_why_not` if it can be grey
- `server.py`: requests; `home.py`: token and logs; `progress.py`: how work reports and is stopped

Rules:
- Raise `Problem` with a message for a designer. Anything else that is raised counts as a bug in Plank.
- Users are designers, not programmers. Every error says what happened and what to do next.
- Never overwrite or delete a locally changed file without asking. This is someone's CAD work.
- Before a push, check that all references resolve inside the project or the parts library (using the
  local Inventor) and show convention warnings. Broken references stop a push; convention warnings do not.
- Upload only missing files. An interrupted push must be safe to run again.
- Download to a temporary file, verify the hash, then rename.
- The library is a separate project. If a library file in use differs from the server's copy, ask the
  designer to push the library first.
- It replaces CacheCAD, which is slow and crashes without logs. Log every operation to a file, catch
  errors at the top level, and show where the log is. Never exit silently.
- Never freeze the window: work runs in `Work`, and asks for dialogs with `work.ask`. Only the first thread may touch
  Tkinter, and dialogs use no `StringVar`.
- Inventor does not lock open files. Ask `files_in_inventor()` before replacing any.
- Import `win32com` only inside `inventor/reader.py`, and only when used, so tests run on Linux.
- Skip what `ignore_folders` and `ignore_files` in `config/convention.yaml` name, such as `.cachecad` and
  Inventor's lock files. The server sends that file to the client. `.cachecad` belongs to the existing
  CacheCAD tool; never change it.
