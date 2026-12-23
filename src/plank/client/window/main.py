"""The main window: choose a project, see what changed, push, pull and check out."""

import contextlib
import ctypes
import logging
import os
import queue
import sys
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk

from plank.client import push
from plank.client.errors import Problem, Stopped
from plank.client.home import (
    Settings,
    SignIn,
    load_settings,
    load_sign_in,
    log_folder,
    refuse_unencrypted,
    save_settings,
    save_sign_in,
)
from plank.client.libraries import (
    LibraryState,
    library_changes,
    library_names,
    library_states,
    link_libraries,
    unpushed_choice,
)
from plank.client.progress import size_text
from plank.client.pull import discard, new_project_file, prepare_pull, run_pull
from plank.client.push import PushPlan  # by name: inside Window, `push` is the method
from plank.client.server import Server
from plank.client.status import WENT_BACK, Status, get_status
from plank.client.window import dialogs
from plank.client.window.tips import Tip
from plank.client.window.work import Work
from plank.client.workspace import ProjectNotes, Workspace
from plank.shared.api import NewProject, Project, ProjectKind, Restore
from plank.shared.log import start_logging
from plank.shared.paths import same_file_key

log = logging.getLogger("plank.client.window")

TICK = 60  # milliseconds between two looks at the work
REFRESH = "Refresh"

HELP = {
    "settings": "The server, your sign-in and the folder that holds your CAD projects.",
    "refresh": "Ask the server and look through your files again. Changes nothing.",
    "open": "Open your CAD folder in Windows.",
    "add": "Make the chosen folder a project. The team sees it once you press Push.",
    "pull": "Download this project's newest version to this PC. Plank asks before replacing your changes.",
    "push": "Upload your changes as a new version for everyone. Save in Inventor first.",
    "history": "See every version, get an old one, or restore it for everyone.",
    "libraries": "See which parts libraries this design uses, and add or remove one.",
    "reserve": "Keep the chosen files for yourself. Nobody else can push changes to them until you push or"
    " release them.",
    "release": "Let others change the chosen files again. Your files stay as they are.",
    "undo": "Put the chosen files back as they were in the version you have. Plank saves copies of yours.",
}


class Window:
    def __init__(self, root: tk.Tk, log_file: Path):
        self.root, self.log_file = root, log_file
        self.work: Work | None = None
        self.server: Server | None = None
        self.projects: list[Project] = []
        self.project = ""  # the chosen one on Plank, or
        self.folder = ""  # the chosen folder that is only on this PC
        self.status: Status | None = None  # of the chosen project; None if it is not on this PC
        self.me = ""
        self.bases: dict[str, str | None] = {}  # the projects on this PC, and the version each came from
        self.changed: dict[str, int] = {}  # how many files and libraries, when Plank last looked
        self._next = ""  # the line that was clicked while Plank was still looking at another project
        self._to_show: queue.Queue[Callable[[], None]] = queue.Queue()
        self._closing = False
        folder = load_settings().workspace
        self.workspace = Workspace(Path(folder)) if folder and Path(folder).is_dir() else None
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.report_callback_exception = self._crashed
        root.after(TICK, self._tick)

    # --- What it looks like ---------------------------------------------------------------------------

    def _build(self) -> None:
        self.root.title("Plank")
        self.root.geometry("1120x700")
        self.root.minsize(860, 480)
        line = font.nametofont("TkDefaultFont").metrics("linespace")
        ttk.Style(self.root).configure("Treeview", rowheight=line + 6)  # text is cut off otherwise
        self.buttons: dict[str, ttk.Button] = {}

        bottom = ttk.Frame(self.root, padding=(10, 4, 10, 10))
        bottom.pack(side="bottom", fill="x")
        self.account = ttk.Label(bottom, foreground="#606060")
        self.account.pack(side="left")
        self.stop_button = ttk.Button(bottom, text="Stop", command=self.stop, state="disabled")
        self.stop_button.pack(side="right")
        self.progress_bar = ttk.Progressbar(bottom, length=260)
        self.progress_bar.pack(side="right", padx=10)
        self.progress_text = ttk.Label(bottom)
        self.progress_text.pack(side="right")

        sides = ttk.PanedWindow(self.root, orient="horizontal")
        sides.pack(fill="both", expand=True)
        left, right = ttk.Frame(sides, padding=(10, 10, 4, 0)), ttk.Frame(sides, padding=(6, 10, 10, 0))
        sides.add(left)
        sides.add(right, weight=1)
        self._build_projects(left)
        self._build_files(right)
        self._update_buttons()

    def _build_projects(self, left: ttk.Frame) -> None:
        bar = ttk.Frame(left)
        bar.pack(fill="x")
        self._button(bar, "settings", "Settings", self.settings)
        self._button(bar, "refresh", "Refresh", self.refresh)
        place = ttk.Frame(left)
        place.pack(fill="x", pady=(10, 4))
        self._button(place, "open", "Open", self.open_folder, side="right")
        self.place = ttk.Label(place, text="No CAD folder yet")
        self.place.pack(side="left")
        below = {"side": "bottom", "fill": "x", "pady": (6, 0)}
        self._button(left, "add", "Add folder to Plank", self.new_project, **below)
        frame = ttk.Frame(left)
        frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(frame, columns=["state"], show="tree", selectmode="browse")
        self.tree.column("#0", width=240)
        self.tree.column("state", width=110, stretch=False)
        self.tree.tag_configure("group", font=("Segoe UI", 9, "bold"))
        bar = ttk.Scrollbar(frame, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self._picked())

    def _build_files(self, right: ttk.Frame) -> None:
        self.headline = ttk.Label(right, font=("Segoe UI", 14, "bold"))
        self.headline.pack(anchor="w")
        self.details = ttk.Label(right, justify="left")
        self.details.pack(anchor="w", fill="x", pady=(2, 8))
        self.details.bind("<Configure>", lambda e: self.details.configure(wraplength=max(e.width - 4, 200)))
        bar = ttk.Frame(right)
        bar.pack(fill="x")
        self._button(bar, "pull", "Pull", self.pull)
        self._button(bar, "push", "Push", self.push)
        self._button(bar, "history", "History", self.history)
        self._button(bar, "libraries", "Libraries", self.libraries)

        find = ttk.Frame(right)
        find.pack(fill="x", pady=(12, 0))
        ttk.Label(find, text="Find a file").pack(side="left")
        self.wanted = tk.StringVar(self.root)
        self.wanted.trace_add("write", lambda *_: self._show_files())
        ttk.Entry(find, textvariable=self.wanted, width=30).pack(side="left", padx=8)
        self.only_changes = tk.BooleanVar(self.root, False)
        ttk.Checkbutton(
            find, text="Only changed or reserved", variable=self.only_changes, command=self._show_files
        ).pack(side="left")

        bar = ttk.Frame(right)
        bar.pack(side="bottom", fill="x")
        ttk.Label(bar, text="Chosen files:").pack(side="left", padx=(0, 8))
        self._button(bar, "reserve", "Reserve", self.reserve)
        self._button(bar, "release", "Release", self.release)
        self._button(bar, "undo", "Undo my changes", self.undo_changes)
        columns = {"file": ("File", 420), "change": ("Changed here", 110), "holder": ("Reserved by", 140)}
        self.files = dialogs.scrolled_list(right, columns, height=5)
        self.files.master.pack_configure(padx=0)
        self.files.tag_configure("changed", background="#fff3cd")
        self.files.tag_configure("mine", background="#dcefe0")
        self.files.bind("<<TreeviewSelect>>", lambda _: self._update_buttons())

    def _button(self, parent, key: str, words: str, action: Callable[[], None], side="left", **place) -> None:
        """A button that explains itself, and says why when it is grey."""
        button = ttk.Button(parent, text=words, command=action)
        button.pack(side=side, **({"padx": (0, 6)} if side == "left" else {}) | place)
        Tip(button, lambda: "\n\n".join(filter(None, [HELP[key], self._why_not().get(key, "")])))
        self.buttons[key] = button

    def _why_not(self) -> dict[str, str]:
        """For each button that can do nothing now, the reason."""
        if self.work is not None:
            return dict.fromkeys(self.buttons, "Plank is working. Wait for it, or press Stop.")
        project, status, why = self._found(), self.status, {}
        if self.workspace is None:
            why["open"] = "Choose your CAD folder in Settings first."
        if not self.folder:
            why["add"] = "Choose a folder under 'Only on this PC' first."
        if project is None:
            why |= dict.fromkeys(
                ("pull", "push", "history", "libraries"), "Choose a project under 'On Plank' first."
            )
        else:
            can_connect = project.id not in self.bases and self._has_folder(project)
            if project.latest is None:
                why["history"] = "Nobody has pushed this project yet."
                if not can_connect:
                    why["pull"] = "Nobody has pushed this project yet, so there is nothing to get."
            if not self._has_folder(project):
                why["push"] = f"Your CAD folder has no folder '{project.folder}'."
            elif project.id in self.bases:
                if status is None:
                    why["push"] = "Plank has not looked through this project yet. Press Refresh."
            else:
                why["push"] = "Press Pull first."
            if project.kind is ProjectKind.LIBRARY:
                why["libraries"] = "This is a parts library itself. Choose a design that uses it."
            elif "push" in why:
                why["libraries"] = why["push"]
        # Pull and Push stay on when nothing seems new: things may have changed since the last look
        chosen = self._selected()
        if status is None or not chosen:
            why |= dict.fromkeys(("reserve", "release", "undo"), "Choose files in the list first.")
            return why
        if status.notes.base is None:
            why["reserve"] = "Push this project first. Until then nobody else has its files."
        elif not self._not_mine(chosen):
            why["reserve"] = "You have reserved these already."
        if not self._mine(chosen):
            why["release"] = "You have not reserved any of these."
        if not self._changed(chosen):
            why["undo"] = "Plank saw no changes in these. If you saved just now, press Refresh."
        return why

    def _update_buttons(self) -> None:
        why = self._why_not()
        for key, button in self.buttons.items():
            button["state"] = "disabled" if key in why else "normal"

    # --- The list of projects -------------------------------------------------------------------------

    def _found(self) -> Project | None:
        return next((p for p in self.projects if p.id == self.project), None)

    def _has_folder(self, project: Project) -> bool:
        return self.workspace is not None and (self.workspace.folder / project.folder).is_dir()

    def _title(self, project: Project) -> str:
        """Designers know a project by its folder. If that has quite another name, the project's own name
        counts, and the folder is named only when it is really on this PC."""
        if dialogs.short_name(project.folder).casefold() == project.id.casefold():
            return project.folder
        return f"{project.id} (folder {project.folder})" if self._has_folder(project) else project.id

    def _line(self) -> str:
        """The chosen line of the list."""
        return f"plank:{self.project}" if self.project else f"folder:{self.folder}" if self.folder else ""

    def _state(self, project: Project) -> str:
        """The few words behind a project in the list."""
        if project.id not in self.bases:
            if project.latest is None:
                return "empty"
            return "not connected" if self._has_folder(project) else "not on this PC"
        if not self._has_folder(project):
            return "folder missing"
        if project.latest is None:
            return "not pushed yet"
        if self.bases[project.id] != project.latest:
            return "newer version"
        count = self.changed.get(project.id)
        return f"{count} changed" if count else "up to date" if count == 0 else project.latest

    def _show_projects(self, folders: list[str]) -> None:
        tree = self.tree
        tree.delete(*tree.get_children())
        for group, words in (("group:plank", "On Plank"), ("group:folder", "Only on this PC")):
            tree.insert("", "end", iid=group, text=words, open=True, tags=("group",))
        order = sorted(self.projects, key=lambda p: (_designs_first(p), self._title(p).casefold()))
        for project in order:
            words, state = self._title(project), self._state(project)
            tree.insert("group:plank", "end", iid=f"plank:{project.id}", text=words, values=[state])
        for folder in folders:
            tree.insert("group:folder", "end", iid=f"folder:{folder}", text=folder)
        self._mark_line()

    def _mark_line(self) -> None:
        line = self._line()
        if line and self.tree.exists(line):
            self.tree.selection_set(line)
            self.tree.see(line)
        else:
            self.tree.selection_set()

    def _picked(self) -> None:
        """A line of the list was clicked. Tk also reports this when Plank itself marks a line."""
        line = next(iter(self.tree.selection()), "")
        if line == (self._next or self._line()):
            return
        if not line or line.startswith("group:") or (self.work and self.work.name != REFRESH):
            self._mark_line()
        elif self.work:  # still looking at another project, which can take minutes: leave that one
            self._next = line
            self.stop()
        else:
            self._open(line)

    def _open(self, line: str) -> None:
        kind, _, name = line.partition(":")
        self.project, self.folder = (name, "") if kind == "plank" else ("", name)
        self._show_choice(None, [])
        if self.project in self.bases:
            self.details["text"] = "Looking for changes..."
        self.refresh()

    def _show_choice(self, status: Status | None, notes: list[str]) -> None:
        """The right side: how the chosen project is, and what to do next."""
        self.status = status
        project = self._found()
        nothing = "Choose a project on the left"
        self.headline["text"] = self._title(project) if project else self.folder or nothing
        if self.folder:
            lines = ["This folder is only on this PC. To share it with the team, press Add folder to Plank."]
        elif project is None:
            lines = ["'On Plank' is what the team shares. 'Only on this PC' is the rest of your CAD folder."]
        elif status is None:
            lines = [self._not_here(project)]
        else:
            if status.latest is None:
                lines = ["Nobody has pushed this project yet. Press Push to upload its files."]
            elif status.behind:
                have = status.notes.base or "no version yet"
                lines = [f"{status.latest} is available; you have {have}. Press Pull to get it."]
            else:
                lines = [f"You have the newest version, {status.latest}."]
            count = len(status.changes)
            files = "1 file" if count == 1 else f"{count} files"
            lines.append(f"{files} changed on this PC." if count else "No files changed on this PC.")
            if status.notes.kind is ProjectKind.DESIGN:
                lines += self._about_libraries(status.notes)
            if status.notes.only is not None:
                lines.append(f"This PC only gets: {', '.join(status.notes.only)}")
        self.details["text"] = "\n".join(lines + notes)
        self._show_files()

    def _about_libraries(self, notes: ProjectNotes) -> list[str]:
        lines = [f"Parts libraries: {', '.join(library_names(notes)) or 'none'}."]
        added, removed = unpushed_choice(notes)
        changes = [f"{words} {', '.join(names)}" for words, names in (("added", added), ("removed", removed))
                   if names]  # fmt: skip
        if changes:
            lines.append(f"You {' and '.join(changes)}. This counts only after your next push.")
        return lines

    def _library_advice(self, state: LibraryState) -> str:
        """What to do about a library that this PC does not have as the design needs it."""
        if state.wanted:
            return (
                f"Library {state.project}: this design was built with {state.wanted}, and this PC has"
                f" {state.here or 'none'}. Choose it on the left and press Pull."
            )
        found = next((p for p in self.projects if p.id == state.project), None)
        if found and found.latest is None:
            return (
                f"Library {state.project}: nobody has pushed it yet. Choose it on the left and press Push,"
                " before you push this design."
            )
        return (
            f"Library {state.project}: this PC does not have it yet. Choose it on the left and press Pull,"
            " before you push this design."
        )

    def _not_here(self, project: Project) -> str:
        if self._has_folder(project):
            if project.latest is None:
                return f"Press Pull to connect your folder '{project.folder}' to this project, then Push."
            return (
                f"Your folder '{project.folder}' is not connected to Plank yet. Press Pull to compare it with"
                f" {project.latest}. Plank asks before it replaces a file that differs."
            )
        if project.id in self.bases:
            return (
                f"The folder '{project.folder}' is not in your CAD folder any more. If you renamed or moved"
                " it, put it back under that name and press Refresh. Pull downloads"
                f" {project.latest} again."
            )
        return f"Not on this PC yet. Press Pull to download {project.latest}."

    # --- The list of files ----------------------------------------------------------------------------

    def _selected(self) -> list[str]:
        return [self.files.set(line, "file") for line in self.files.selection()]

    def _mine(self, files: list[str]) -> list[str]:
        mine = {same_file_key(lock.path) for lock in self.status.locks if lock.person == self.status.me}
        return [path for path in files if same_file_key(path) in mine]

    def _not_mine(self, files: list[str]) -> list[str]:
        mine = self._mine(files)
        return [path for path in files if path not in mine]

    def _changed(self, files: list[str]) -> list[str]:
        changed = {same_file_key(change.path) for change in self.status.changes}
        return [path for path in files if same_file_key(path) in changed]

    def _show_files(self) -> None:
        self.files.delete(*self.files.get_children())
        if self.status is None:
            self._update_buttons()
            return
        changes = {same_file_key(change.path): change for change in self.status.changes}
        holders = {same_file_key(lock.path): lock.person for lock in self.status.locks}
        paths = {same_file_key(file.path): file.path for file in self.status.notes.files}
        paths |= {key: change.path for key, change in changes.items()}
        wanted = self.wanted.get().strip().casefold()
        for key in sorted(paths, key=lambda key: (key not in changes, key not in holders, key)):
            kind, holder = changes[key].kind if key in changes else "", holders.get(key, "")
            if (wanted and wanted not in key) or (self.only_changes.get() and not (kind or holder)):
                continue
            mine = holder == self.status.me
            tags = ("mine",) if mine else ("changed",) if kind else ()
            shown = f"{holder} (you)" if mine else holder
            self.files.insert("", "end", iid=key, values=(paths[key], kind, shown), tags=tags)
        self._update_buttons()

    # --- Running work ---------------------------------------------------------------------------------

    def start(self, name: str, job: Callable[[Work], None]) -> None:
        """Run `job` beside the window. One at a time."""
        if self.work is not None:
            return
        self.work = Work(name, job, self._to_show.put)
        self._update_buttons()
        self.stop_button["state"] = "normal"
        self.work.start()

    def stop(self) -> None:
        if self.work:
            self.work.stop()
            self.stop_button["state"] = "disabled"

    def close(self) -> None:
        """Never cut off work in the middle: ask it to stop, and close when it has."""
        if self.work is None:
            self.root.destroy()
        elif messagebox.askyesno("Plank", "Plank is still working. Stop it and close?", parent=self.root):
            if self.work is None:  # it finished while the question was open
                self.root.destroy()
                return
            self._closing = True
            self.stop()

    def _tick(self) -> None:
        self.root.after(TICK, self._tick)
        while True:
            try:
                change = self._to_show.get_nowait()
            except queue.Empty:
                break
            change()
        work = self.work
        if work is None:
            return
        amount = f"  {size_text(work.done)} of {size_text(work.total)}" if work.total else ""
        self.progress_text["text"] = f"{work.text}{amount}"
        if work.total:
            self.progress_bar.configure(mode="determinate", maximum=work.total, value=work.done)
        else:
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.step(3)
        if not work.busy and self._to_show.empty():
            self._finished(work)

    def _finished(self, work: Work) -> None:
        self.work = None
        self._update_buttons()
        self.stop_button["state"] = "disabled"
        self.progress_text["text"] = ""
        self.progress_bar.configure(mode="determinate", value=0)
        clicked, self._next = self._next, ""
        if self._closing:
            self.root.destroy()
            return
        if clicked:
            self._open(clicked)
            return
        if (work.problem or work.cancelled) and not self.projects:
            self.headline["text"] = "Plank has no list of projects yet"
            self.details["text"] = "Press Refresh to try again, or check the server in Settings."
        if work.problem:
            self.show_problem(work.name, work.problem)

    def show_problem(self, name: str, problem: Problem) -> None:
        lines = [*problem.files, "", f"Log: {self.log_file}"]
        dialogs.ListDialog(self.root, name, problem.message, lines, "OK").wait()

    def _crashed(self, kind, error, trace) -> None:
        log.critical("problem in the window", exc_info=(kind, error, trace))
        messagebox.showerror(
            "Plank", f"Plank had an unexpected problem. Try it once more.\n\nLog: {self.log_file}"
        )

    # --- The work itself. Each `job` runs in the second thread ----------------------------------------

    def refresh(self) -> None:
        self.start(REFRESH, self._look)

    def _look(self, work: Work) -> None:
        """Ask the server and look through the files again, then show it."""
        if self.server is None:
            try:
                self.server = Server(load_sign_in())
            except Problem:
                self._sign_in(work)
        if self.workspace is None:
            work.ask(self._ask_workspace)
        work.step("Asking the server")
        self.me, on_server = self.server.me().name, self.server.projects()
        self.projects = self._worth_showing(on_server)
        names = {project.id for project in self.projects}
        self.bases = {name: self._base(name) for name in self.workspace.projects() if name in names}
        folders = self._unshared_folders()
        if self.project not in names:
            self.project = ""
        if self.folder not in folders:
            self.folder = ""
        if not self._line():
            self.project = self._design_here()
        work.tell(lambda: self._show_left(folders))
        status, notes = None, []
        if self.project in self.bases and self._has_folder(self._found()):
            project = self.project
            with self.workspace.alone():
                status = get_status(self.workspace, self.server, project, work)
            added, removed = unpushed_choice(status.notes)
            self.bases[project] = status.notes.base
            self.changed[project] = len(status.changes) + len(added) + len(removed)
            notes = [
                self._library_advice(state)
                for state in library_states(self.workspace, status.notes)
                if state.too_old
            ]
            if status.server_went_back:
                notes.append(WENT_BACK)

        def show():
            self._show_left(folders)
            if not self._next:
                self._show_choice(status, notes)

        work.tell(show)

    def _show_left(self, folders: list[str]) -> None:
        self.account["text"] = f"Signed in as {self.me}"
        self.place["text"] = self.workspace.folder.name or str(self.workspace.folder)
        if not self._next:  # otherwise the line that was just clicked would lose its mark
            self._show_projects(folders)

    def _worth_showing(self, on_server: list[Project]) -> list[Project]:
        """The server's projects and those added here but not pushed yet, without any that have neither files
        on the server nor a folder here: nobody can do anything with those."""
        known, found = {project.id for project in on_server}, list(on_server)
        for name in self.workspace.projects():
            if name not in known:
                with contextlib.suppress(Problem):
                    notes = self.workspace.load(name)
                    if notes.base is None:
                        found.append(Project(id=name, folder=notes.folder, kind=notes.kind, latest=None))
        return [project for project in found if project.latest or self._has_folder(project)]

    def _base(self, project: str) -> str | None:
        """Damaged notes are reported when their project is chosen. They must not hide the others."""
        with contextlib.suppress(Problem):
            return self.workspace.load(project).base
        return None

    def _unshared_folders(self) -> list[str]:
        """The folders in the CAD folder that are no project on the server."""
        used = {same_file_key(project.folder) for project in self.projects}
        try:
            names = [folder.name for folder in self.workspace.folder.iterdir() if folder.is_dir()]
        except OSError as error:
            raise Problem(
                f"Your CAD folder {self.workspace.folder} cannot be read: {error.strerror}. Choose it"
                " again in Settings."
            ) from error
        return sorted((n for n in names if n[0] != "." and same_file_key(n) not in used), key=str.casefold)

    def _design_here(self) -> str:
        """What to show at first: a project on this PC, designs before libraries, or nothing."""
        return next((p.id for p in sorted(self.projects, key=_designs_first) if p.id in self.bases), "")

    def pull(self) -> None:
        self._on_project("Pull", lambda work, project: self._pull(work, project))

    def _pull(self, work: Work, project: str, version: str | None = None) -> None:
        with self.workspace.alone():
            plan = prepare_pull(self.workspace, self.server, project, work, version=version)
            answers = {}
            if plan.conflicts:
                answers = work.ask(lambda: dialogs.ConflictDialog(self.root, plan.conflicts).wait())
            saved = run_pull(self.workspace, self.server, plan, answers, work)
            needed = [
                state
                for state in library_states(self.workspace, self.workspace.load(project))
                if state.too_old and state.wanted
            ]
        if plan.status.server_went_back:
            work.ask(lambda: self._tell(WENT_BACK, []))
        if saved:
            work.ask(lambda: self._tell("Your replaced files are saved in:", [str(saved)]))
        if made := new_project_file(self.workspace.folder, work):
            work.ask(lambda: self._tell(made, []))
        for state in needed:
            words = f"{project} needs the library {state.project} {state.wanted}. Get its newest version now?"
            if work.ask(lambda words=words: self._yes_or_no(words)) == "yes":
                self._pull(work, state.project)

    def push(self) -> None:
        self._on_project("Push", self._push)

    def _push(self, work: Work, project: str) -> None:
        workspace, server = self.workspace, self.server
        with workspace.alone():
            try:
                plan = push.start_push(workspace, server, project, work)
            except push.TopUnknown:
                folder = workspace.folder / workspace.load(project).folder
                top = work.ask(lambda: self._ask_top(folder))
                plan = push.start_push(workspace, server, project, work, top)
            status, message = plan.status, "Sent again"
            if not plan.done_before:
                if not push.has_something_to_push(status, plan.manifest):
                    words = "You have no changes to push."
                    if plan.is_design:
                        words += " To add or remove a parts library of this design, press Libraries."
                    raise Problem(words)
                unclaimed = push.find_unclaimed(status)
                libraries = library_changes(status.notes.libraries, plan.libraries)
                message, include, leave_out = work.ask(
                    lambda: dialogs.PushDialog(
                        self.root, project, status.changes, unclaimed, libraries
                    ).wait()
                )
                push.decide(plan, include, leave_out)
                if not push.has_something_to_push(status, plan.manifest):
                    raise Problem("You left out every change, so there is nothing to push.")
                if plan.is_design:
                    self._check(work, plan)
                    if not push.has_something_to_push(status, plan.manifest):
                        raise Problem(
                            "The design still uses the parts library that you removed, so Plank added it"
                            " again. Nothing else changed, so there is nothing to push."
                        )
            version = push.run_push(workspace, server, plan, message, work)
        work.ask(lambda: self._tell(f"Pushed {project} {version.version}. Everyone can pull it now.", []))

    def _check(self, work: Work, plan: PushPlan) -> None:
        try:
            warnings = push.check_design(self.workspace, self.server, plan, work)
        except Problem as problem:
            log.error("the check stopped the push: %s %s", problem.message, problem.files)
            lines = [*problem.files, "", f"Log: {self.log_file}"]
            words = (
                f"{problem.message}\n\nOnly push anyway if the team knows about it. The history will say so."
            )
            work.ask(
                lambda: dialogs.ListDialog(
                    self.root, "Check for missing files", words, lines, "Push anyway"
                ).wait()
            )
            return
        if warnings and push.has_something_to_push(plan.status, plan.manifest):
            words = "Inventor found every file that the design uses. You can push, but look at these first:"
            work.ask(lambda: dialogs.ListDialog(self.root, "Before you push", words, warnings, "Push").wait())

    def history(self) -> None:
        self._on_project("History", self._history)

    def _history(self, work: Work, project: str) -> None:
        work.step("Asking the server")
        versions = self.server.versions(project)
        if not versions:
            raise Problem(f"{project} has no versions yet.")
        design = self.server.project(project).kind is ProjectKind.DESIGN
        what, version = work.ask(lambda: dialogs.HistoryDialog(self.root, project, versions, design).wait())
        if what == "get":
            self._pull(work, project, version)
            return
        words = f"Release the files of {version} as the newest version of {project}, for everyone?"
        if work.ask(lambda: self._yes_or_no(words)) == "yes":
            wanted = Restore(base_version=versions[0].version, message=f"Restored {version}")
            self.server.restore(project, version, wanted)

    def libraries(self) -> None:
        self._on_project("Libraries", self._libraries)

    def _libraries(self, work: Work, project: str) -> None:
        work.step("Asking the server")
        self.projects = self._worth_showing(self.server.projects())
        with self.workspace.alone():
            choices = self._library_choices(self.workspace.load(project))
            if not choices:
                raise Problem(
                    "There is no parts library on Plank yet. To make one, choose its folder under 'Only on"
                    " this PC', press Add folder to Plank, and tick 'This is a parts library'."
                )
            add, remove = work.ask(lambda: dialogs.LibrariesDialog(self.root, project, choices).wait())
            if not add and not remove:
                return
            notes = link_libraries(self.workspace, self.server, project, add, remove)
            missing = [s.project for s in library_states(self.workspace, notes) if s.here is None]
        pushed = {found.id for found in self.projects if found.latest}
        for library in missing:
            if library not in add or library not in pushed:
                continue  # what to do about it is shown beside the design
            words = (
                f"This PC does not have the library {library}. You need it here before you can push"
                f" {project}. Get it now? A large library can take a while."
            )
            if work.ask(lambda words=words: self._yes_or_no(words)) == "yes":
                self._pull(work, library)

    def _library_choices(self, notes: ProjectNotes) -> list[dialogs.LibraryChoice]:
        """Every parts library there is, those that the design uses first."""
        used = {state.project: state for state in library_states(self.workspace, notes)}
        libraries = {p.id: p for p in self.projects if p.kind is ProjectKind.LIBRARY}
        on_this_pc, choices = set(self.workspace.projects()), []
        for name in sorted(used.keys() | libraries.keys(), key=lambda n: (n not in used, n.casefold())):
            library, state = libraries.get(name), used.get(name)
            here = self._base(name) if name in on_this_pc else None
            if library and library.latest is None:
                note = "not pushed yet"
            else:
                note = f"this PC has {here}" if here else "not on this PC"
            if state and state.wanted:
                note = f"built with {state.wanted}, {note}"
            title = self._title(library) if library else name
            choices.append(dialogs.LibraryChoice(name, title, note, state is not None))
        return choices

    def reserve(self) -> None:
        def job(work, status, files):
            self.server.check_out(status.notes.project, files, status.notes.base)

        self._on_files("Reserve", self._not_mine, job)

    def release(self) -> None:
        def job(work, status, files):
            self.server.undo_check_out(status.notes.project, files)

        self._on_files("Release", self._mine, job)

    def undo_changes(self) -> None:
        def job(work, status, files):
            words = (
                "Put these files back as they were in the version you have? Copies of yours are saved first."
            )
            work.ask(
                lambda: dialogs.ListDialog(self.root, "Undo my changes", words, files, "Put back").wait()
            )
            with self.workspace.alone():
                now = get_status(self.workspace, self.server, status.notes.project, work)
                saved = discard(self.workspace, self.server, now, files, work)
            if saved:
                work.ask(lambda: self._tell("Copies of your files are saved in:", [str(saved)]))

        self._on_files("Undo my changes", self._changed, job)

    def new_project(self) -> None:
        folder = self.folder

        def job(work: Work) -> None:
            name, library = work.ask(lambda: dialogs.NewProjectDialog(self.root, folder).wait())
            kind = ProjectKind.LIBRARY if library else ProjectKind.DESIGN
            try:
                new = NewProject(id=name, folder=folder, kind=kind)
            except ValueError:
                raise Problem("The name may have letters, digits, - and _, up to 64. Try another.") from None
            with self.workspace.alone():
                push.create_project(self.workspace, self.server, new)
            self.project, self.folder = new.id, ""
            self._look(work)

        if folder:
            self.start("Add folder to Plank", job)

    def settings(self) -> None:
        server = f"{self.me or 'Not signed in'}, on {self.server.address}" if self.server else "Not signed in"
        folder = str(self.workspace.folder) if self.workspace else "Not chosen yet"
        answer = dialogs.SettingsDialog(self.root, server, folder, str(self.log_file.parent)).wait()
        if answer == "folder":
            self.choose_workspace()
        elif answer == "sign in":
            self.sign_in()

    def open_folder(self) -> None:
        if self.workspace is not None and os.name == "nt":
            os.startfile(self.workspace.folder)

    def choose_workspace(self) -> None:
        if self._ask_workspace():
            self.status, self.project, self.folder = None, "", ""
            self.bases, self.changed = {}, {}
            self.refresh()

    def sign_in(self) -> None:
        def job(work: Work) -> None:
            self._sign_in(work)
            self._look(work)

        self.start("Sign in", job)

    def _sign_in(self, work: Work) -> None:
        old = self.server.address if self.server else ""
        address, token = work.ask(lambda: dialogs.SignInDialog(self.root, old).wait())
        sign_in = SignIn(server=address, token=token)
        refuse_unencrypted(sign_in.server)
        work.step("Signing in")
        server = Server(sign_in)
        server.me()  # raises if the token is wrong
        save_sign_in(sign_in)
        self.server = server

    # --- Small questions, asked in the window's own thread --------------------------------------------

    def _ask_workspace(self) -> Path | None:
        folder = filedialog.askdirectory(
            parent=self.root,
            title="Choose your CAD folder: the one that holds all your projects, not one project",
            mustexist=True,
        )
        if not folder:
            return None
        chosen = Path(folder)
        above = _above_projects(chosen)
        if above != chosen:
            words = (
                f"'{chosen.name}' looks like a single project, because it has Inventor files in it. Your CAD"
                f" folder is the one that holds all your projects.\n\nUse {above} instead?"
            )
            answer = messagebox.askyesnocancel("Plank", words, parent=self.root)
            if answer is None:
                return None
            chosen = above if answer else chosen
        self.workspace = Workspace.find(chosen) or Workspace(chosen)
        save_settings(Settings(workspace=str(self.workspace.folder)))
        return self.workspace.folder

    def _ask_top(self, folder: Path) -> str | None:
        """Plank cannot tell which file is the whole machine."""
        while True:
            chosen = filedialog.askopenfilename(
                parent=self.root,
                title="Choose the top assembly: the file that holds the whole machine",
                initialdir=folder,
                filetypes=[("Inventor assembly", "*.iam")],
            )
            if not chosen:
                return None
            if Path(chosen).resolve().is_relative_to(folder):
                return Path(chosen).resolve().relative_to(folder).as_posix()
            words = f"That file is not in {folder}. Choose the top assembly of this project."
            messagebox.showinfo("Plank", words, parent=self.root)

    def _tell(self, words: str, lines: list[str]) -> bool:
        dialogs.ListDialog(self.root, "Plank", words, lines, "OK").wait()
        return True

    def _yes_or_no(self, words: str) -> str:
        return "yes" if messagebox.askyesno("Plank", words, parent=self.root) else "no"

    # --- Help for the buttons -------------------------------------------------------------------------

    def _on_project(self, name: str, job: Callable[[Work, str], None]) -> None:
        """Run `job` for the chosen project, and look again afterwards, also when it failed."""
        project = self.project

        def whole(work: Work) -> None:
            if not project or self.server is None or self.workspace is None:
                self._look(work)
                return
            try:
                job(work, project)
            except (Problem, Stopped):
                work.go_on()
                with contextlib.suppress(Problem, Stopped):
                    self._look(work)
                raise
            self._look(work)

        self.start(name, whole)

    def _on_files(
        self,
        name: str,
        fitting: Callable[[list[str]], list[str]],
        job: Callable[[Work, Status, list[str]], None],
    ) -> None:
        """Run `job` for those of the chosen files that it can do something for."""
        status = self.status
        files = fitting(self._selected()) if status else []
        if files:
            self._on_project(name, lambda work, _: job(work, status, files))


def _designs_first(project: Project) -> bool:
    return project.kind is not ProjectKind.DESIGN


def _above_projects(folder: Path) -> Path:
    """The nearest folder, from `folder` upwards, that has no Inventor parts or assemblies directly in it."""
    while folder.parent != folder and any(f.suffix.lower() in (".iam", ".ipt") for f in folder.iterdir()):
        folder = folder.parent
    return folder


def main() -> int:
    log_file = start_logging("window", log_folder(), console=False)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if os.name == "nt":
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on screens with scaling
    root = tk.Tk()
    window = Window(root, log_file)
    root.after(200, window.refresh)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
