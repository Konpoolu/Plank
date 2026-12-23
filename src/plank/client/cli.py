"""The file manager's command line: plank --help"""

import argparse
import getpass
import logging
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from plank.client.errors import Problem, Stopped
from plank.client.home import (
    SignIn,
    forget_sign_in,
    load_sign_in,
    log_folder,
    refuse_unencrypted,
    save_sign_in,
)
from plank.client.libraries import library_names, library_states, link_libraries
from plank.client.progress import Progress, size_text
from plank.client.pull import Keep, discard, new_project_file, prepare_pull, run_pull
from plank.client.push import (
    check_design,
    create_project,
    decide,
    find_unclaimed,
    has_something_to_push,
    need_short,
    run_push,
    start_push,
)
from plank.client.server import Server
from plank.client.status import WENT_BACK, Status, get_status
from plank.client.workspace import ProjectNotes, Workspace, is_selected
from plank.shared.api import NewProject, ProjectKind, Restore
from plank.shared.log import start_logging
from plank.shared.paths import same_file_key

log = logging.getLogger("plank.client")


def main(arguments: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # an old console must not crash on an accent
    options = _parser().parse_args(arguments)
    log_file = start_logging("client", log_folder(), console=False)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    log.info("command: %s", options.command)
    try:
        options.run(options)
        return 0
    except Problem as problem:
        log.error("%s %s", problem.message, problem.files)
        _say(f"\n{problem.message}")
        _list(problem.files)
    except (KeyboardInterrupt, Stopped):
        log.info("stopped by the user")
        _say("\nStopped. No half-finished version was released. Run the same command to continue.")
    except Exception:
        log.exception("unexpected problem")
        _say(
            "\nPlank had an unexpected problem and stopped. Run the same command again. If it keeps"
            " happening,"
        )
        _say("send the log to whoever looks after Plank.")
    _say(f"Log: {log_file}")
    return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="plank", description="Push and pull versions of Inventor projects.")
    parser.add_argument("--workspace", type=Path, help="the folder that holds the project folders")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, run, text, *, project=True):
        added = commands.add_parser(name, help=text, description=text)
        if project:
            added.add_argument(
                "project", nargs="?", help="can be left out when there is only one it could be"
            )
        added.set_defaults(run=run)
        return added

    added = command("sign-in", _sign_in, "connect this PC to a Plank server with a token", project=False)
    added.add_argument("server", help="such as http://192.168.1.10:8420")
    command("sign-out", _sign_out, "forget the token on this PC", project=False)
    command("window", _window, "open the window", project=False)
    command("projects", _projects, "list the projects on the server", project=False)

    added = command("create", _create, "make a folder of the workspace a new project", project=False)
    added.add_argument("project", help="a short name without spaces, such as 27ABC")
    added.add_argument("folder", help="its folder in the workspace")
    added.add_argument("--library", action="store_true", help="it is a parts library, not a design")

    added = command("libraries", _libraries, "show or change which parts libraries a design uses")
    added.add_argument("--add", action="append", default=[], metavar="LIBRARY", help="repeatable")
    added.add_argument("--remove", action="append", default=[], metavar="LIBRARY", help="repeatable")

    command("status", _status, "show what changed here and on the server")
    command("history", _history, "list the versions of a project")

    added = command("pull", _pull, "get the newest version")
    added.add_argument("--version", help="get this version instead, such as v0003")
    added.add_argument(
        "--only", action="append", metavar="PATH", help="get only this file or folder; repeatable"
    )
    added.add_argument(
        "--also", action="append", metavar="PATH", help="add this file or folder to those you get; repeatable"
    )
    added.add_argument("--everything", action="store_true", help="stop limiting what is downloaded")
    both = added.add_mutually_exclusive_group()
    both.add_argument("--keep-mine", action="store_true", help="where both changed a file, keep mine")
    both.add_argument(
        "--take-theirs", action="store_true", help="where both changed a file, save mine, take theirs"
    )

    added = command("push", _push, "release your changes as a new version")
    added.add_argument("-m", "--message", help="what you changed")
    added.add_argument("--top", help="the top assembly, if Plank cannot tell")
    added.add_argument(
        "--unchecked",
        choices=("include", "leave-out"),
        help="what to do with changed files that you have not checked out, instead of asking",
    )
    added.add_argument(
        "--leave-out", action="append", default=[], metavar="PATH", help="do not push this change; repeatable"
    )

    added.add_argument(
        "--no-check", action="store_true", help="do not let Inventor look for missing files first"
    )

    for name, run, text in (
        ("check-out", _check_out, "reserve files, so that only you can push changes to them"),
        ("undo-check-out", _undo_check_out, "give files back that you checked out"),
    ):
        added = command(name, run, text)
        added.add_argument(
            "--file",
            action="append",
            required=True,
            dest="files",
            metavar="PATH",
            help="or a folder; repeatable",
        )

    added = command("restore", _restore, "release an old version again, as the newest one")
    added.add_argument("--version", required=True, help="the old version, such as v0003")
    added.add_argument("-m", "--message", help="why")

    added = command("discard", _discard, "undo your changes to some files; your copies are saved first")
    added.add_argument(
        "--file", action="append", required=True, dest="files", metavar="PATH", help="repeatable"
    )
    return parser


# --- Commands -----------------------------------------------------------------------------------------


def _sign_in(options) -> None:
    # Asked for, never an option: options stay visible in the history of the console
    token = getpass.getpass("Token (it stays hidden while you paste it): ").strip()
    sign_in = SignIn(server=options.server, token=token)
    refuse_unencrypted(sign_in.server)
    name = Server(sign_in).me().name
    save_sign_in(sign_in)
    _say(f"Signed in to {sign_in.server} as {name}.")


def _sign_out(options) -> None:
    forget_sign_in()
    _say("Signed out on this PC. To stop the token everywhere, cancel it on the server's Tokens page.")


def _window(options) -> None:
    from plank.client.window.main import main as open_window  # only here: Linux servers have no Tkinter

    open_window()


def _projects(options) -> None:
    for project in _server().projects():
        _say(f"{project.id:24} {project.latest or 'empty':8} {project.kind:8} {project.folder}")


def _create(options) -> None:
    workspace = Workspace.find(_start(options)) or Workspace(_start(options))
    kind = ProjectKind.LIBRARY if options.library else ProjectKind.DESIGN
    try:
        new = NewProject(id=options.project, folder=options.folder.rstrip("/\\"), kind=kind)
    except ValueError:
        raise Problem(
            "The project name may have letters, digits, - and _, up to 64. The folder must be one folder"
            f" directly in {workspace.folder}."
        ) from None
    with workspace.alone():
        create_project(workspace, _server(), new)
    _say(f"{new.id} is ready. Send its files with: plank push {new.id}")


def _libraries(options) -> None:
    workspace, project = _where(options)
    if options.add or options.remove:
        with workspace.alone():
            notes = link_libraries(workspace, _server(), project, options.add, options.remove)
        _say("This becomes part of the design with your next push.")
    else:
        notes = workspace.load(project)
    if not library_names(notes):
        _say(f"{project} uses no parts library. Add one with: plank libraries {project} --add LIBRARY")
    _show_libraries(workspace, notes, every=True)


def _show_libraries(workspace: Workspace, notes: ProjectNotes, *, every: bool = False) -> None:
    for state in library_states(workspace, notes):
        if every or state.here != state.wanted:
            built = f"built with {state.wanted}" if state.wanted else "new for this design"
            _say(f"  library {state.project}: {built}, this PC has {state.here or 'none'}")
        if state.too_old:
            _say(f"    Get it with: plank pull {state.project}")


def _status(options) -> None:
    workspace, project = _where(options)
    with workspace.alone(), _Show() as progress:
        status = get_status(workspace, _server(), project, progress)
    notes = status.notes
    _say(f"{notes.project} in {workspace.folder / notes.folder}")
    _say(
        f"Your files are based on {notes.base or 'no version yet'}; the newest is {status.latest or 'none'}."
    )
    _show_libraries(workspace, notes)
    if notes.only is not None:
        _say(f"This PC only gets: {', '.join(notes.only)}")
    if status.server_went_back:
        _say(WENT_BACK)
    if status.behind:
        _say("Someone released a newer version. Get it with: plank pull")
    if not status.changes:
        _say("You have no changes.")
    unclaimed = {change.path: change for change in find_unclaimed(status)}
    for change in status.changes:
        note = ""
        if change.path in unclaimed:
            holder = unclaimed[change.path].holder
            note = f"  (checked out by {holder})" if holder else "  (not checked out)"
        _say(f"  {change.kind:8} {change.path}{note}")
    if status.locks:
        _say("Checked out:")
    for lock in status.locks:
        _say(f"  {lock.person:12} {lock.path}")


def _history(options) -> None:
    server = _server()
    project = options.project or _where(options)[1]
    found = server.project(project)
    for version in server.versions(found.id):
        when = datetime.fromisoformat(version.released_at).astimezone()
        _say(f"{version.version}  {when:%Y-%m-%d %H:%M}  {version.pushed_by}  ({version.files} files, "
             f"{size_text(version.bytes)})")  # fmt: skip
        _say(f"       {version.message}")
        if found.kind is ProjectKind.DESIGN and not version.references_checked:
            _say("       (not checked for missing files)")


def _pull(options) -> None:
    started = time.monotonic()
    if options.version:
        _need_version_name(options.version)
    server = _server()
    workspace = Workspace.find(_start(options)) or Workspace(_start(options))
    project = options.project or _where(options)[1]
    with workspace.alone():
        with _Show() as progress:
            only = [path.replace("\\", "/").strip("/") for path in options.only] if options.only else None
            also = [path.replace("\\", "/").strip("/") for path in options.also] if options.also else None
            plan = prepare_pull(
                workspace, server, project, progress,
                version=options.version, only=only, also=also, everything=options.everything,
            )  # fmt: skip
        answers = {}
        for conflict in plan.conflicts:
            if options.keep_mine or options.take_theirs:
                answers[conflict.path] = Keep.MINE if options.keep_mine else Keep.THEIRS
                continue
            _say(f"\n{conflict.path}: {conflict.explain()}.")
            mine = _ask("Keep [m]ine, or take [t]heirs and save a copy of mine?", "mt") == "m"
            answers[conflict.path] = Keep.MINE if mine else Keep.THEIRS
        with _Show() as progress:
            saved = run_pull(workspace, server, plan, answers, progress)
    seconds = time.monotonic() - started
    _say(f"{plan.status.notes.project} is at {plan.version or 'no version yet'}.")
    updated = len(plan.write) + sum(answer is Keep.THEIRS for answer in answers.values())
    _say(f"{updated} files updated, {len(plan.remove)} removed, in {seconds:.1f} s.")
    _show_libraries(workspace, workspace.load(plan.status.notes.project))
    if plan.status.server_went_back:
        _say(WENT_BACK)
    if plan.mine:
        _say(f"{len(plan.mine)} files that only you changed were left alone.")
    if saved:
        _say(f"Your replaced files are saved in {saved}")
    if made := _new_project_file(workspace):
        _say(made)


def _new_project_file(workspace: Workspace) -> str | None:
    with _Show() as progress:
        return new_project_file(workspace.folder, progress)


def _push(options) -> None:
    server = _server()
    workspace, project = _where(options)
    top = options.top.replace("\\", "/") if options.top else None
    with workspace.alone():
        with _Show() as progress:
            plan = start_push(workspace, server, project, progress, top)
        status = plan.status
        if status.server_went_back:
            _say(WENT_BACK)
        for change in status.changes[:40]:
            _say(f"  {change.kind:8} {change.path}")
        if len(status.changes) > 40:
            _say(f"  and {len(status.changes) - 40} more")
        if not plan.done_before:
            leave_out = _known_changes(status, options.leave_out)
            include, others = _decide_unclaimed(status, options.unchecked, leave_out)
            decide(plan, include, leave_out | others)
        if not has_something_to_push(status, plan.manifest):
            _say("There is nothing to push.")
            return
        message = options.message or _ask("What did you change?")
        need_short(message)
        started = time.monotonic()
        if plan.is_design and not plan.done_before:
            if options.no_check:
                _say("Not checked for missing files. The history will say so.")
            else:
                with _Show() as progress:
                    warnings = check_design(workspace, server, plan, progress)
                _say(
                    f"Inventor found every file that the design uses, in {time.monotonic() - started:.1f} s."
                )
                if warnings:
                    _say("These do not stop the push:")
                    _list(warnings[:30])
                    if len(warnings) > 30:
                        _say(f"  and {len(warnings) - 30} more, which are in the log")
                if not has_something_to_push(status, plan.manifest):
                    _say(
                        "The design still uses the parts library that you removed, so Plank added it again."
                        " Nothing else changed, so there is nothing to push."
                    )
                    return
            if not plan.libraries:
                _say(f"It uses no parts library. If it should: plank libraries {project} --add LIBRARY")
        started = time.monotonic()
        with _Show() as progress:
            version = run_push(workspace, server, plan, message, progress)
    _say(
        f"Released {project} {version.version} with {version.files} files in"
        f" {time.monotonic() - started:.1f} s."
    )


def _known_changes(status: Status, paths: list[str]) -> set[str]:
    changed = {same_file_key(change.path): change.path for change in status.changes}
    wanted = [path.replace("\\", "/") for path in paths]
    unknown = [path for path in wanted if same_file_key(path) not in changed]
    if unknown:
        raise Problem("These files have no changes to leave out. Check the names.", unknown)
    return {changed[same_file_key(path)] for path in wanted}


def _decide_unclaimed(status: Status, choice: str | None, leave_out: set[str]) -> tuple[list[str], set[str]]:
    """Ask about each changed file that the designer has not checked out. Returns (include, leave out)."""
    open_changes = [change for change in find_unclaimed(status) if change.path not in leave_out]
    held = [change for change in open_changes if change.holder]
    free = [change for change in open_changes if not change.holder]
    include, skip = [], set()
    if held:
        _say("\nYou changed these files, but someone else has checked them out. You cannot push them now:")
        _list([f"{change.path} ({change.holder})" for change in held])
        if choice != "leave-out" and _ask("Push the rest without them? [y/n]", "yn") == "n":
            raise Stopped()
        skip |= {change.path for change in held}
    if free and choice is None:
        _say(
            "\nThese files changed, but you did not check them out. Inventor may have re-saved them by"
            " itself:"
        )
        _list([f"{change.kind:8} {change.path}" for change in free])
        answer = _ask("[i]nclude them all, [l]eave them all out, or [c]hoose for each?", "ilc")
        choice = {"i": "include", "l": "leave-out"}.get(answer)
    for change in free:
        if choice == "include" or (choice is None and _ask(f"Include {change.path}? [y/n]", "yn") == "y"):
            include.append(change.path)
        else:
            skip.add(change.path)
    if skip:
        _say(f"{len(skip)} changed files stay on this PC only. Undo such a change with: plank discard")
    return include, skip


def _chosen_files(status: Status, paths: list[str]) -> list[str]:
    """The files of the version that these names mean. A folder means everything in it."""
    wanted = [path.replace("\\", "/").strip("/") for path in paths]
    for path in wanted:
        if not any(is_selected(file.path, [path]) for file in status.notes.files):
            raise Problem(
                f"{path} is not in {status.notes.project} {status.notes.base}. New files need no check-out."
            )
    return [file.path for file in status.notes.files if is_selected(file.path, wanted)]


def _check_out(options) -> None:
    server = _server()
    workspace, project = _where(options)
    with workspace.alone(), _Show() as progress:
        status = get_status(workspace, server, project, progress)
        files = _chosen_files(status, options.files)
        server.check_out(project, files, status.notes.base)
    _say(
        f"You checked out {len(files)} files. Others cannot push changes to them until you push or give them"
        " back."
    )


def _undo_check_out(options) -> None:
    server = _server()
    workspace, project = _where(options)
    with workspace.alone(), _Show() as progress:
        status = get_status(workspace, server, project, progress)
    wanted = [path.replace("\\", "/").strip("/") for path in options.files]
    mine = [x.path for x in status.locks if x.person == status.me and is_selected(x.path, wanted)]
    if not mine:
        raise Problem("You have none of these files checked out. See the list with: plank status")
    server.undo_check_out(project, mine)
    _say(f"You gave back {len(mine)} files. Any changes stay on this PC; undo them with: plank discard")


def _restore(options) -> None:
    server = _server()
    workspace, project = _where(options)
    base = workspace.load(project).base
    if base is None:
        raise Problem(f"Pull {project} first.")
    _need_version_name(options.version)
    message = options.message or f"Restored {options.version}"
    need_short(message)
    version = server.restore(project, options.version, Restore(base_version=base, message=message))
    _say(
        f"{version.version} now has the files of {options.version}. Get them on this PC with: plank pull"
        f" {project}"
    )


def _discard(options) -> None:
    server = _server()
    workspace, project = _where(options)
    with workspace.alone(), _Show() as progress:
        status = get_status(workspace, server, project, progress)
        files = [path.replace("\\", "/") for path in options.files]
        saved = discard(workspace, server, status, files, progress)
    _say(f"Put back {len(files)} files." + (f" Your copies are saved in {saved}" if saved else ""))


# --- Help for the commands ----------------------------------------------------------------------------


def _server() -> Server:
    return Server(load_sign_in())


def _start(options) -> Path:
    start = options.workspace or Path.cwd()
    if not start.is_dir():
        raise Problem(f"There is no folder {start}. Check --workspace.")
    return start


def _where(options) -> tuple[Workspace, str]:
    """The workspace and the project a command is about."""
    start = _start(options)
    workspace = Workspace.find(start)
    if workspace is None:
        raise Problem(
            f"{start} is not a Plank workspace. Go to the folder that holds your project folders, or name it"
            " with --workspace. To begin, use: plank pull PROJECT"
        )
    here = workspace.projects()
    if options.project:
        for project in here:
            if project.casefold() == options.project.casefold():
                return workspace, project
        raise Problem(
            f"{options.project} is not in this workspace. Get it with: plank pull {options.project}", here
        )
    inside = [p for p in here if start.resolve().is_relative_to(workspace.folder / workspace.load(p).folder)]
    if len(inside or here) == 1:
        return workspace, (inside or here)[0]
    raise Problem("Which project do you mean? Name one of these after the command.", here)


def _need_version_name(text: str) -> None:
    if not re.fullmatch("v[0-9]{4,9}", text):
        raise Problem(f"'{text}' is not a version. They look like v0003. See them with: plank history")


def _say(text: str) -> None:
    print(text, flush=True)


def _list(files: list[str]) -> None:
    for file in files:
        _say(f"  {file}")


def _ask(question: str, letters: str = "") -> str:
    """Ask until the answer is usable. Never guess: without a person, stop."""
    while True:
        try:
            answer = input(f"{question} ").strip()
        except EOFError:
            raise Problem(f"Plank needs an answer and nobody can give one here: {question}") from None
        if answer and not letters:
            return answer
        if answer and answer[0].lower() in letters:
            return answer[0].lower()


class _Show(Progress):
    """One line that keeps changing on a console, or one line per step when the output goes to a file."""

    def __init__(self):
        super().__init__()
        self._live, self._last, self._step = sys.stdout.isatty(), 0.0, ""

    def __enter__(self) -> "_Show":
        return self

    def __exit__(self, *_) -> None:
        if self._live:
            print("\r" + " " * 78 + "\r", end="", flush=True)

    def show(self, text: str, done: int, total: int) -> None:
        if not self._live:
            if text != self._step:
                _say(f"{text}...")
            self._step = text
        elif done in (0, total) or time.monotonic() - self._last > 0.1:
            self._last = time.monotonic()
            percent = f" {min(done * 100 // total, 100)}%" if total else ""
            print(f"\r{text}...{percent}"[:78].ljust(78), end="", flush=True)


if __name__ == "__main__":
    sys.exit(main())
