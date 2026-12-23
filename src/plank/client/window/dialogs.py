"""The questions the window asks. Each returns the answer, or None if the designer closed it."""

import os
import re
import tkinter as tk
from dataclasses import dataclass
from datetime import datetime
from tkinter import ttk

from plank.client.errors import Problem
from plank.client.pull import Conflict, Keep
from plank.client.push import Unclaimed, need_short
from plank.client.status import Change
from plank.shared.api import Version

SPACE = {"padx": 10, "pady": 5}


class Dialog(tk.Toplevel):
    """A small window in front of the main one. Subclasses add what is in it and say what the answer is."""

    def __init__(self, parent: tk.Misc, title: str, ok: str):
        super().__init__(parent)
        self.withdraw()
        self.title(title)
        self.answer = None
        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        buttons = ttk.Frame(self, padding=(10, 0, 10, 10))
        buttons.pack(fill="x", side="bottom")
        if ok != "OK":  # with only OK there is nothing to cancel
            ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text=ok, command=self.finish).pack(side="right", padx=8)
        self.warning = ttk.Label(buttons, foreground="#b00020")
        self.warning.pack(side="left")
        self.fill(body)
        self.bind("<Escape>", lambda _: self.destroy())
        self.transient(parent)
        self.update_idletasks()
        self.geometry(f"+{parent.winfo_rootx() + 40}+{parent.winfo_rooty() + 40}")
        self.deiconify()

    def fill(self, body: ttk.Frame) -> None:
        raise NotImplementedError

    def read(self):
        """The answer, or None with a text in `warning` when something is still missing."""
        raise NotImplementedError

    def finish(self) -> None:
        self.answer = self.read()
        if self.answer is not None:
            self.destroy()

    def wait(self):
        self.grab_set()
        self.focus_set()
        self.wait_window()
        return self.answer


def text(body: tk.Misc, words: str) -> ttk.Label:
    label = ttk.Label(body, text=words, wraplength=620, justify="left")
    label.pack(anchor="w", **SPACE)
    return label


def entry(body: tk.Misc, label: str, value: str = "", hidden: bool = False) -> ttk.Entry:
    """No StringVar in dialogs: Python may clean one up in the second thread, and that can crash."""
    text(body, label)
    field = ttk.Entry(body, width=70, show="*" if hidden else "")
    field.insert(0, value)
    field.pack(fill="x", padx=10, pady=(0, 5))
    return field


def scrolled_list(body: tk.Misc, columns: dict[str, tuple[str, int]], height: int = 10) -> ttk.Treeview:
    """A table with a scroll bar. `columns` maps a name to its heading and width."""
    frame = ttk.Frame(body)
    frame.pack(fill="both", expand=True, **SPACE)
    table = ttk.Treeview(frame, columns=list(columns), show="headings", height=height, selectmode="extended")
    for number, (name, (heading, width)) in enumerate(columns.items()):
        table.heading(name, text=heading, anchor="w")
        table.column(name, width=width, stretch=number == 0)
    bar = ttk.Scrollbar(frame, command=table.yview)
    table.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    table.pack(side="left", fill="both", expand=True)
    return table


class SignInDialog(Dialog):
    def __init__(self, parent, server: str = ""):
        self._old = server
        super().__init__(parent, "Connect this PC to Plank", "Sign in")

    def fill(self, body):
        self.server = entry(body, "Address of the Plank server, such as http://192.168.1.10:8420", self._old)
        self.token = entry(
            body, "Token. Make one of the kind 'File manager' on the server's Tokens page.", hidden=True
        )

    def read(self):
        server, token = self.server.get().strip().rstrip("/"), self.token.get().strip()
        if not server or not token:
            self.warning["text"] = "Fill in both."
            return None
        return server, token


class ChoicesDialog(Dialog):
    """A list where a click on a line changes the answer for it. Also works for hundreds of lines."""

    words: dict  # answer: the text that is shown for it

    def make_table(
        self, body, names: list[str], notes: list[str], answer_heading: str, start, heading: str = "File"
    ) -> None:
        columns = {"file": (heading, 400), "note": ("", 300), "answer": (answer_heading, 190)}
        self.table = scrolled_list(body, columns, height=min(max(len(names), 4), 16))
        self.answers = {}
        for number, (name, note) in enumerate(zip(names, notes)):
            self.answers[str(number)] = start
            shown = self.words.get(start, "Click to choose")
            self.table.insert("", "end", iid=str(number), values=(name, note, shown))
        self.table.bind("<ButtonRelease-1>", self._clicked)

    def all_buttons(self, body) -> None:
        """Give every line the same answer at once."""
        buttons = ttk.Frame(body)
        buttons.pack(anchor="w", padx=10)
        for answer, word in self.words.items():
            ttk.Button(buttons, text=f"All: {word}", command=lambda a=answer: self.set_all(a)).pack(
                side="left", padx=(0, 8)
            )

    def _clicked(self, event) -> None:
        line = self.table.identify_row(event.y)
        if line:
            order = list(self.words)
            old = self.answers[line]
            self.set(line, order[(order.index(old) + 1) % len(order)] if old in order else order[0])

    def set(self, line: str, answer) -> None:
        self.answers[line] = answer
        self.table.set(line, "answer", self.words[answer])

    def set_all(self, answer) -> None:
        for line in self.answers:
            self.set(line, answer)


class PushDialog(ChoicesDialog):
    """What changed, the message, and which of the files that were not reserved to include.

    `libraries` says what changes about the parts libraries.
    The answer is (message, files to reserve, files to leave out).
    """

    words = {True: "Include", False: "Leave out"}

    def __init__(
        self, parent, project: str, changes: list[Change], unclaimed: list[Unclaimed], libraries: list[str]
    ):
        self._changes, self._libraries = changes, libraries
        self._free = [change for change in unclaimed if not change.holder]
        self._held = [change for change in unclaimed if change.holder]
        super().__init__(parent, f"Push {project}", "Push")

    def fill(self, body):
        asked = {change.path for change in (*self._free, *self._held)}
        sure = [change for change in self._changes if change.path not in asked]
        self.message = entry(body, "What did you change? Everyone sees this in the history.")
        if sure:
            text(body, f"{len(sure)} files are new, or reserved by you. They are pushed:")
            table = scrolled_list(body, {"file": ("File", 640), "kind": ("Change", 100)}, min(len(sure), 6))
            for change in sure:
                table.insert("", "end", values=(change.path, change.kind))
        if self._libraries:
            text(body, "Parts libraries of this version:\n" + "\n".join(f"    {x}" for x in self._libraries))
        if self._held:
            people = ", ".join(sorted({change.holder for change in self._held}))
            names = "\n".join(f"    {change.path} ({change.holder})" for change in self._held[:10])
            text(body, f"These stay on this PC only, because {people} reserved them:\n{names}")
        self.answers = {}
        if self._free:
            text(
                body,
                "You changed these without reserving them. Inventor may have saved them again by itself."
                " Choose for each one. A file that you leave out stays changed on this PC only.",
            )
            names = [change.path for change in self._free]
            self.make_table(body, names, [change.kind for change in self._free], "In this version?", None)
            self.all_buttons(body)

    def read(self):
        if not self.message.get().strip():
            self.warning["text"] = "Write what you changed."
            return None
        try:
            need_short(self.message.get().strip())
        except Problem as problem:
            self.warning["text"] = problem.message
            return None
        if None in self.answers.values():
            self.warning["text"] = "Choose for every file in the list."
            return None
        include = [c.path for number, c in enumerate(self._free) if self.answers[str(number)]]
        leave_out = {c.path for c in (*self._free, *self._held)} - set(include)
        return self.message.get().strip(), include, leave_out


class ConflictDialog(ChoicesDialog):
    """Both the designer and someone else changed these files. The answer is {path: Keep}."""

    words = {Keep.MINE: "Keep mine", Keep.THEIRS: "Take theirs, save mine"}

    def __init__(self, parent, conflicts: list[Conflict]):
        self._conflicts = conflicts
        super().__init__(parent, "Both you and someone else changed files", "Pull")

    def fill(self, body):
        text(
            body,
            "CAD files cannot be merged. Choose for each file. If you take theirs, a copy of yours is saved"
            " in Documents, in the folder 'Plank saved copies'.",
        )
        names = [conflict.path for conflict in self._conflicts]
        self.make_table(body, names, [c.explain() for c in self._conflicts], "Which one?", None)
        self.all_buttons(body)

    def read(self):
        if None in self.answers.values():
            self.warning["text"] = "Choose for every file."
            return None
        return {c.path: self.answers[str(number)] for number, c in enumerate(self._conflicts)}


@dataclass(frozen=True)
class LibraryChoice:
    """One line of the LibrariesDialog."""

    project: str
    title: str
    note: str  # which version is where
    used: bool


class LibrariesDialog(ChoicesDialog):
    """Which parts libraries a design uses. The answer is (libraries to add, libraries to remove)."""

    words = {True: "Used", False: "Not used"}

    def __init__(self, parent, project: str, choices: list[LibraryChoice]):
        self._project, self._choices = project, choices
        super().__init__(parent, f"Parts libraries of {project}", "Save")

    def fill(self, body):
        text(body, f"Which parts libraries does {self._project} use? Click a line to change it.")
        titles, notes = [c.title for c in self._choices], [c.note for c in self._choices]
        self.make_table(body, titles, notes, "In this design", False, heading="Parts library")
        for number, choice in enumerate(self._choices):
            self.set(str(number), choice.used)
        text(
            body,
            "A change counts only after your next push. Until then it is only on this PC. Your files stay as"
            " they are.",
        )

    def read(self):
        changed = [c.project for number, c in enumerate(self._choices) if self.answers[str(number)] != c.used]
        used = {choice.project for choice in self._choices if choice.used}
        return [name for name in changed if name not in used], [name for name in changed if name in used]


class ListDialog(Dialog):
    """Shows lines and asks whether to go on. The answer is True."""

    def __init__(self, parent, title: str, words: str, lines: list[str], ok: str):
        self._words, self._lines = words, lines
        super().__init__(parent, title, ok)

    def fill(self, body):
        text(body, self._words)
        if self._lines:
            frame = ttk.Frame(body)
            frame.pack(fill="both", expand=True, **SPACE)
            box = tk.Text(
                frame,
                font="TkDefaultFont",
                width=100,
                height=min(len(self._lines) + 1, 16),
                wrap="word",
                relief="flat",
            )
            bar = ttk.Scrollbar(frame, command=box.yview)
            box.configure(yscrollcommand=bar.set)
            bar.pack(side="right", fill="y")
            box.pack(side="left", fill="both", expand=True)
            box.insert("1.0", "\n".join(self._lines))
            box.configure(state="disabled")

    def read(self):
        return True


def short_name(folder: str) -> str:
    """The name that Plank suggests for a project in this folder: 'Robot 2030' becomes 'Robot-2030'."""
    return re.sub(r"[^A-Za-z0-9_-]+", "-", folder).strip("-_")[:64]


class NewProjectDialog(Dialog):
    """The answer is (short name, whether it is a library)."""

    def __init__(self, parent, folder: str):
        self._folder = folder
        super().__init__(parent, "Add folder to Plank", "Add")

    def fill(self, body):
        text(
            body,
            f"This makes '{self._folder}' a project. Its files stay where they are. The team sees the project"
            " once you press Push.",
        )
        self.name = entry(body, "Short name without spaces, for commands", short_name(self._folder))
        self.library = ttk.Checkbutton(body, text="This is a parts library, which several designs share")
        self.library.state(["!alternate"])  # without a variable it starts as neither on nor off
        self.library.pack(anchor="w", **SPACE)

    def read(self):
        if not self.name.get().strip():
            self.warning["text"] = "Give it a short name."
            return None
        return self.name.get().strip(), self.library.instate(["selected"])


class SettingsDialog(Dialog):
    """What is set up once. The answer is "folder", "sign in", or "" when nothing has to change."""

    def __init__(self, parent, server: str, folder: str, logs: str):
        self._server, self._cad, self._logs = server, folder, logs
        super().__init__(parent, "Settings", "OK")

    def fill(self, body):
        rows = (
            ("Signed in as", self._server, "Sign in again...", lambda: self._finish("sign in")),
            ("CAD folder", self._cad, "Change...", lambda: self._finish("folder")),
            ("Logs", self._logs, "Open", self._open_logs),
        )
        body.columnconfigure(1, weight=1)
        for row, (name, value, words, action) in enumerate(rows):
            ttk.Label(body, text=name).grid(row=row, column=0, sticky="w", **SPACE)
            ttk.Label(body, text=value, wraplength=420).grid(row=row, column=1, sticky="w", **SPACE)
            ttk.Button(body, text=words, command=action).grid(row=row, column=2, sticky="ew", **SPACE)
        about = ttk.Label(
            body,
            text="The CAD folder holds all your projects side by side, each in its own folder.",
            foreground="#606060",
        )
        about.grid(row=len(rows), column=0, columnspan=3, sticky="w", **SPACE)

    def read(self):
        return ""

    def _finish(self, what: str) -> None:
        self.answer = what
        self.destroy()

    def _open_logs(self) -> None:
        if os.name == "nt":
            os.startfile(self._logs)


class HistoryDialog(Dialog):
    """The versions of a project. The answer is ("get" or "restore", version)."""

    def __init__(self, parent, project: str, versions: list[Version], design: bool):
        self._versions, self._design = versions, design
        super().__init__(parent, f"History of {project}", "Get this version")

    def fill(self, body):
        columns = {
            "message": ("What changed", 380),
            "version": ("Version", 70),
            "when": ("When", 130),
            "who": ("Who", 100),
            "check": ("", 190),
        }
        self.table = scrolled_list(body, columns, height=14)
        self.table.configure(selectmode="browse")
        for v in self._versions:
            check = "" if v.references_checked or not self._design else "not checked for missing files"
            when = f"{datetime.fromisoformat(v.released_at).astimezone():%Y-%m-%d %H:%M}"
            self.table.insert(
                "", "end", iid=v.version, values=(v.message, v.version, when, v.pushed_by, check)
            )
        text(
            body,
            "Getting a version changes only this PC. Restoring releases its files again as the newest"
            " version, for everyone. Old versions always stay.",
        )
        ttk.Button(body, text="Restore it for everyone", command=self._restore).pack(anchor="w", **SPACE)

    def _restore(self) -> None:
        self._finish("restore")

    def read(self):
        return self._chosen("get")

    def _finish(self, what: str) -> None:
        self.answer = self._chosen(what)
        if self.answer:
            self.destroy()

    def _chosen(self, what: str):
        if not self.table.selection():
            self.warning["text"] = "Choose a version first."
            return None
        return what, self.table.selection()[0]
