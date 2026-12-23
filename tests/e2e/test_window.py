"""The designers' window against a real server. The dialogs are answered by the test instead of a person."""

import os
import shutil
import time

import pytest
from plank_lab import FOLDER, ROBOT, Pc

from plank.client import push
from plank.client.errors import Problem
from plank.client.home import Settings, SignIn, load_sign_in, save_settings
from plank.client.inventor import Reading
from plank.client.pull import Keep
from plank.client.server import Server
from plank.server.api.accounts import Role
from plank.shared.api import NewProject

tk = pytest.importorskip("tkinter")

TOP = "27ABC-000 Robot.iam"
ARM = "27ABC-300/27ABC-300 Arm.iam"
CHECK_DESIGN = push.check_design  # the real one, which `person` replaces


class Person:
    """Uses the window. `answers` says what they do in each dialog, by the name of its class."""

    def __init__(self, pc: Pc, root, monkeypatch):
        from plank.client.window import dialogs
        from plank.client.window.main import Window

        self.pc, self.answers, self.seen = pc, {}, []
        for name in ("PushDialog", "ConflictDialog", "ListDialog", "HistoryDialog", "SignInDialog",
                     "NewProjectDialog", "LibrariesDialog"):  # fmt: skip
            monkeypatch.setattr(getattr(dialogs, name), "wait", lambda d, name=name: self.answer(d, name))
        save_settings(Settings(workspace=str(pc.workspace)))
        self.window = Window(root, pc.home / "window.log")
        monkeypatch.setattr(self.window, "_yes_or_no", lambda words: self.answers.get("yes or no", "no"))
        self.do(self.window.refresh)

    def answer(self, dialog, name):
        """A dialog is open and would now wait for the person."""
        if name == "ListDialog":
            self.seen.append("\n".join([dialog._words, *dialog._lines]))
        answer = self.answers.get(name)
        result = answer(dialog) if answer else True if name == "ListDialog" else None
        dialog.destroy()
        return result

    def do(self, action) -> str:
        """Press a button, wait until the work is done, and return what the dialogs said."""
        self.seen.clear()
        action()
        end = time.monotonic() + 60
        while self.window.work is not None:
            assert time.monotonic() < end, "the window never finished"
            self.window.root.update()
            time.sleep(0.005)
        return "\n".join(self.seen)

    def choose(self, *paths):
        table = self.window.files
        table.selection_set([line for line in table.get_children() if table.set(line, "file") in paths])
        self.window.root.update()

    def open(self, line: str) -> str:
        """Click a line in the list of projects."""
        self.window.tree.selection_set(line)
        self.window.root.update()
        return self.do(lambda: None)

    def projects(self) -> dict[str, str]:
        """The list on the left: its lines, and the words behind each."""
        tree = self.window.tree
        lines = [line for group in tree.get_children() for line in tree.get_children(group)]
        return {line: tree.set(line, "state") for line in lines}

    def grey(self) -> set[str]:
        return {key for key, button in self.window.buttons.items() if str(button["state"]) == "disabled"}

    def rows(self) -> dict[str, tuple]:
        table = self.window.files
        return {table.set(x, "file"): table.item(x, "values")[1:] for x in table.get_children()}


@pytest.fixture(scope="module")
def screen():
    """One main window for all tests, because making many in one program sometimes fails on Windows."""
    try:
        root = tk.Tk()
    except tk.TclError:
        if os.name == "nt":
            raise
        pytest.skip("this computer has no screen")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def person(ana, screen, monkeypatch):
    monkeypatch.setenv("PLANK_HOME", str(ana.home))
    monkeypatch.setattr(push, "check_design", lambda *_: [])
    yield Person(ana, screen, monkeypatch)
    for waiting in screen.tk.splitlist(screen.tk.call("after", "info")):
        screen.after_cancel(waiting)
    for widget in screen.winfo_children():
        widget.destroy()


def send(message, include=True):
    def answer(dialog):
        dialog.message.insert(0, message)
        if dialog.answers:
            dialog.set_all(include)
        return dialog.read()

    return answer


def test_closing_when_the_work_ends_during_the_question(person, monkeypatch):
    """The window stayed open, and closed by itself after the next thing that the designer did."""
    window, closed = person.window, []
    monkeypatch.setattr(window.root, "destroy", lambda: closed.append(True))

    def yes_but_late(*_, **__):
        person.do(lambda: None)
        return True

    monkeypatch.setattr("plank.client.window.main.messagebox.askyesno", yes_but_late)
    window.refresh()
    window.close()
    assert closed == [True] and not window._closing


def test_it_shows_how_things_are(person):
    window = person.window
    assert window.headline["text"] == "robot (folder 27ABC Robot)"
    assert window.details["text"] == (
        "You have the newest version, v0001.\nNo files changed on this PC.\nParts libraries: none."
    )
    assert person.projects() == {"plank:robot": "up to date"}
    assert person.rows() == {path: ("", "") for path in ROBOT}
    person.pc.write({ARM: b"changed"})
    person.do(window.refresh)
    assert next(iter(person.rows().items())) == (ARM, ("changed", ""))  # changes come first
    assert person.projects() == {"plank:robot": "1 changed"}
    window.wanted.set("plâte")
    assert len(person.rows()) == 1
    window.wanted.set("")
    window.only_changes.set(True)
    window._show_files()
    assert list(person.rows()) == [ARM]


def test_reserve_push_and_history(person, ben):
    window = person.window
    person.choose(TOP)
    assert {"release", "undo"} <= person.grey() and "reserve" not in person.grey()
    person.do(window.reserve)
    assert person.rows()[TOP] == ("", "Ana (you)")
    person.choose(TOP)
    assert "release" not in person.grey() and "reserve" in person.grey()
    person.do(window.release)
    assert person.rows()[TOP] == ("", "")
    person.choose(TOP)
    person.do(window.reserve)
    person.pc.write({TOP: b"top 2", "New.ipt": b"new"})
    person.answers["PushDialog"] = send("from the window")
    assert "Pushed robot v0002" in person.do(window.push)
    assert "v0002" in window.details["text"] and person.rows()[TOP] == ("", "")
    ben.ok("pull")
    assert ben.files() == person.pc.files()
    assert "from the window" in ben.ok("history")

    person.answers["HistoryDialog"] = lambda dialog: ("restore", "v0001")
    person.do(window.history)  # answers "no" to "are you sure"
    assert person.pc.lab.versions() == 2
    person.answers["yes or no"] = "yes"
    person.do(window.history)
    assert person.pc.lab.versions() == 3 and "v0003 is available" in window.details["text"]
    assert person.projects() == {"plank:robot": "newer version"}
    person.do(window.pull)
    assert person.pc.files() == ROBOT


def test_files_that_were_not_reserved(person):
    window = person.window
    person.pc.write({TOP: b"meant", ARM: b"re-saved"})

    def unfinished(dialog):
        assert dialog.read() is None and "Write" in dialog.warning["text"]
        dialog.message.insert(0, "x" * 501)
        assert dialog.read() is None and "at most 500" in dialog.warning["text"]
        dialog.message.delete(0, "end")
        dialog.message.insert(0, "second")
        assert dialog.read() is None and "every file" in dialog.warning["text"]
        dialog.set("0", True)  # in the order of the list: the top assembly
        dialog.set("1", False)
        return dialog.read()

    person.answers["PushDialog"] = unfinished
    person.do(window.push)
    assert {p: r[0] for p, r in person.rows().items() if r[0]} == {ARM: "changed"}
    person.answers["PushDialog"] = send("x", include=False)
    assert "left out every change" in person.do(window.push)
    person.choose(ARM)
    assert "Copies of your files" in person.do(window.undo_changes)
    assert person.pc.files() == ROBOT | {TOP: b"meant"}


def test_closing_the_push_dialog_pushes_nothing(person):
    person.pc.write({TOP: b"top 2"})
    assert person.do(person.window.push) == ""  # they pressed Cancel, so no second dialog says so
    assert person.pc.lab.versions() == 1 and person.pc.server.locks("robot") == []


def test_a_conflict_is_a_question(person, ben):
    window = person.window
    ben.write({TOP: b"from Ben", ARM: b"from Ben"})
    ben.ok("push", "-m", "Ben")
    person.pc.write({TOP: b"mine", ARM: b"mine too"})
    person.answers["PushDialog"] = send("x")
    assert "Ben released v0002" in person.do(window.push)

    def choose(dialog):
        assert dialog.read() is None
        dialog.set("0", Keep.MINE)
        dialog.set("1", Keep.THEIRS)
        return dialog.read()

    person.answers["ConflictDialog"] = choose
    assert "replaced files are saved" in person.do(window.pull)
    files = person.pc.files()
    assert (files[TOP], files[ARM]) == (b"mine", b"from Ben")
    assert person.pc.saved() == {"27ABC-300 Arm.iam": b"mine too"}


def test_a_missing_file_can_be_pushed_anyway(person, monkeypatch):
    def check(*_):
        raise Problem("Nothing was pushed.", ["not found: Bolt.ipt"])

    monkeypatch.setattr(push, "check_design", check)
    person.pc.write({TOP: b"top 2"})
    person.answers["PushDialog"] = send("second")
    person.answers["ListDialog"] = lambda dialog: None  # Cancel
    assert "not found: Bolt.ipt" in person.do(person.window.push)
    assert person.pc.lab.versions() == 1
    person.answers["ListDialog"] = lambda dialog: True
    person.do(person.window.push)
    newest = person.pc.server.versions("robot")[0]
    assert newest.version == "v0002" and not newest.references_checked


def test_a_needed_library_is_offered(person, lab):
    other = Pc(lab, "Cleo")
    other.write({"M3.ipt": b"m3"}, "Bolts")
    other.ok("create", "bolts", "Bolts", "--library")
    other.ok("push", "bolts", "-m", "first")
    other.ok("pull", "robot")
    other.ok("libraries", "robot", "--add", "bolts")
    other.ok("push", "robot", "-m", "with bolts")
    person.answers["yes or no"] = "yes"
    person.do(person.window.pull)
    assert person.pc.files("Bolts") == {"M3.ipt": b"m3"}


@pytest.fixture
def bolts(person):
    """A parts library on Plank and on this PC that the robot does not name. The robot has no changes."""
    person.pc.write({"M3.ipt": b"m3"}, "Bolts")
    person.pc.ok("create", "bolts", "Bolts", "--library")
    person.pc.ok("push", "bolts", "-m", "first")
    person.do(person.window.refresh)


def mark(**wanted):
    """Say in the dialog which libraries are used. The dialog has to offer exactly these."""

    def answer(dialog):
        assert [choice.project for choice in dialog._choices] == list(wanted)
        for number, used in enumerate(wanted.values()):
            dialog.set(str(number), used)
        return dialog.read()

    return answer


def linked(person, version):
    manifest = person.pc.server.manifest("robot", version)
    return {library.project: library.version for library in manifest.libraries}


def test_a_library_is_linked_to_a_design_without_changes(person, bolts):
    """K53: the push stopped before Inventor's check, the only thing that linked libraries."""
    window, changes = person.window, []
    assert "press Libraries" in person.do(window.push)
    person.answers["LibrariesDialog"] = mark(bolts=True)
    assert person.do(window.libraries) == ""
    assert "Parts libraries: bolts.\nYou added bolts. This counts only after" in window.details["text"]
    assert person.projects()["plank:robot"] == "1 changed"
    assert person.pc.lab.versions() == 1  # nobody else sees it yet

    def message(text):
        def answer(dialog):
            changes.append(dialog._libraries)
            return send(text)(dialog)

        return answer

    person.answers["PushDialog"] = message("now with bolts")
    assert "Pushed robot v0002" in person.do(window.push)
    assert linked(person, "v0002") == {"bolts": "v0001"}
    assert "Parts libraries: bolts." in window.details["text"] and "You added" not in window.details["text"]

    person.answers["LibrariesDialog"] = mark(bolts=False)
    person.do(window.libraries)
    assert "Parts libraries: none.\nYou removed bolts." in window.details["text"]
    person.answers["PushDialog"] = message("without bolts")
    person.do(window.push)
    assert linked(person, "v0003") == {}
    assert changes == [["bolts v0001 (added)"], ["bolts (removed)"]]


def test_closing_the_libraries_or_saving_them_unchanged_changes_nothing(person, bolts):
    person.answers["LibrariesDialog"] = lambda dialog: None
    person.do(person.window.libraries)
    person.answers["LibrariesDialog"] = lambda dialog: dialog.read()
    person.do(person.window.libraries)
    assert person.pc.ok("libraries", "robot").startswith("robot uses no parts library")
    assert "no changes to push" in person.do(person.window.push)


def test_only_designs_have_libraries(person, bolts):
    assert "libraries" not in person.grey()
    person.open("plank:bolts")
    assert "libraries" in person.grey() and "Parts libraries" not in person.window.details["text"]
    assert "parts library itself" in person.window._why_not()["libraries"]
    assert "press Libraries" not in person.do(person.window.push)


def test_there_may_be_no_library_at_all(person):
    assert "no parts library on Plank yet" in person.do(person.window.libraries)


def test_an_added_library_that_is_not_here_is_offered(person, lab):
    window, other = person.window, Pc(lab, "Cleo")
    other.write({"M3.ipt": b"m3"}, "Bolts")
    other.ok("create", "bolts", "Bolts", "--library")
    other.ok("push", "bolts", "-m", "first")
    person.answers["LibrariesDialog"] = mark(bolts=True)
    person.do(window.libraries)  # answers "no" to getting it
    assert "Library bolts: this PC does not have it yet" in window.details["text"]
    person.answers["LibrariesDialog"] = mark(bolts=False)
    person.do(window.libraries)
    person.answers |= {"LibrariesDialog": mark(bolts=True), "yes or no": "yes"}
    person.do(window.libraries)
    assert person.pc.files("Bolts") == {"M3.ipt": b"m3"} and "Library bolts" not in window.details["text"]
    person.answers["PushDialog"] = send("with bolts")
    person.do(window.push)
    assert linked(person, "v0002") == {"bolts": "v0001"}


def test_an_added_library_that_nobody_pushed_is_pushed_first(person):
    person.pc.write({"M3.ipt": b"m3"}, "Bolts")
    person.pc.ok("create", "bolts", "Bolts", "--library")
    person.answers["LibrariesDialog"] = mark(bolts=True)
    person.do(person.window.libraries)
    assert "Library bolts: nobody has pushed it yet" in person.window.details["text"]


def test_a_removed_library_that_is_still_used_comes_back(person, bolts, monkeypatch):
    person.pc.ok("libraries", "robot", "--add", "bolts")
    person.pc.ok("push", "robot", "-m", "with bolts")
    person.answers |= {"LibrariesDialog": mark(bolts=False), "PushDialog": send("without bolts")}
    person.do(person.window.libraries)

    def found(*_):
        used = [str(person.pc.workspace / "Bolts" / "M3.ipt")]
        return Reading(
            used=used, missing=[], missing_sources=[], unreadable=[], project_file="Pretend.ipj", seconds=1
        )

    monkeypatch.setattr(push, "check_design", CHECK_DESIGN)
    monkeypatch.setattr(push, "read_references", found)
    assert "still uses the parts library" in person.do(person.window.push)
    assert person.pc.lab.versions() == 2


def test_problems_never_close_the_window(person, monkeypatch):
    window = person.window
    monkeypatch.setattr(push, "start_push", lambda *_: 1 / 0)
    output = person.do(window.push)
    assert "unexpected problem" in output and "window.log" in output
    window.server = Server(SignIn(server="http://127.0.0.1:9", token="x"))  # nothing answers there
    assert "Log: " in person.do(window.refresh)
    assert str(window.buttons["refresh"]["state"]) == "normal"


def test_stop(person, monkeypatch):
    def slow(workspace, server, project, work, *_):
        work.step("Waiting")
        person.window._to_show.put(person.window.stop)
        while True:
            time.sleep(0.01)
            work.moved(0)

    monkeypatch.setattr(push, "start_push", slow)
    assert "Stopped" in person.do(person.window.push)
    assert "v0001" in person.window.details["text"]


def test_a_folder_becomes_a_project(person):
    def fill_in(dialog):
        assert dialog.name.get() == "Bolts-2026"  # suggested from the folder
        dialog.name.delete(0, "end")
        assert dialog.read() is None
        dialog.name.insert(0, "bolts")
        dialog.library.invoke()
        return dialog.read()

    window = person.window
    person.answers["NewProjectDialog"] = fill_in
    person.pc.write({"M3.ipt": b"m3"}, "Bolts 2026")
    person.do(window.refresh)
    assert "add" in person.grey() and "folder:Bolts 2026" in person.projects()
    person.open("folder:Bolts 2026")
    assert window.headline["text"] == "Bolts 2026" and person.rows() == {}
    assert {"pull", "push", "history"} <= person.grey() and "add" not in person.grey()
    person.do(window.new_project)
    assert window.headline["text"] == "bolts (folder Bolts 2026)" and "Press Push" in window.details["text"]
    assert person.projects() == {"plank:robot": "up to date", "plank:bolts": "not pushed yet"}
    assert person.pc.server.find_project("bolts") is None  # nobody else sees it before the push
    person.answers["PushDialog"] = send("first")
    assert "Pushed bolts v0001" in person.do(window.push)
    assert person.pc.server.project("bolts").kind == "library"


def test_nothing_is_chosen_that_is_not_on_this_pc(person, lab):
    """An empty project of someone else once filled the window of a designer who had never used it."""
    person.pc.server.create_project(NewProject(id="empty-one", folder="Gone", kind="design"))
    window = person.window
    window.workspace = type(window.workspace)(lab.folder / "New CAD")
    window.workspace.folder.mkdir()
    window.project = ""
    person.do(window.refresh)
    assert window.headline["text"] == "Choose a project on the left"
    assert person.projects() == {"plank:robot": "not on this PC"}  # the empty one has nothing to offer
    assert {"pull", "push", "history"} <= person.grey()
    assert window.tree.item("plank:robot", "text") == "robot"  # not the folder, which is not on this PC
    person.open("plank:robot")
    assert "pull" not in person.grey() and "push" in person.grey()
    assert "Press Pull to download v0001" in window.details["text"]
    person.do(window.pull)
    assert len(person.rows()) == len(ROBOT) and "push" not in person.grey()


def test_a_project_folder_that_disappeared(person):
    window, robot = person.window, person.pc.workspace / "27ABC Robot"
    robot.rename(robot.with_name("Renamed"))
    person.do(window.refresh)
    assert person.projects() == {"plank:robot": "folder missing", "folder:Renamed": ""}
    assert "any more" in window.details["text"] and person.rows() == {}
    assert "push" in person.grey() and "pull" not in person.grey()
    person.do(window.pull)
    assert person.pc.files() == ROBOT and person.projects()["plank:robot"] == "up to date"


def test_a_new_project_whose_folder_disappeared_leaves_nothing(person):
    person.pc.write({"M3.ipt": b"m3"}, "Bolts")
    person.pc.ok("create", "bolts", "Bolts")
    person.do(person.window.refresh)
    assert person.projects()["plank:bolts"] == "not pushed yet"
    shutil.rmtree(person.pc.workspace / "Bolts")
    person.do(person.window.refresh)
    assert person.projects() == {"plank:robot": "up to date"}


def test_a_folder_that_is_not_connected_yet(person, lab):
    """A designer who already has the files, for example from CacheCAD, loses nothing by pulling."""
    window, workspace = person.window, lab.folder / "Old CAD"
    (workspace / "27ABC Robot").mkdir(parents=True)
    (workspace / "27ABC Robot" / TOP).write_bytes(b"my own")
    window.workspace = type(window.workspace)(workspace)
    window.project = ""
    person.do(window.refresh)
    assert person.projects()["plank:robot"] == "not connected"
    person.open("plank:robot")
    asked = []
    person.answers["ConflictDialog"] = lambda dialog: asked.append(len(dialog.answers))  # closes it
    person.do(window.pull)
    assert asked == [1] and (workspace / "27ABC Robot" / TOP).read_bytes() == b"my own"


def test_another_project_can_be_chosen_while_plank_looks(person, monkeypatch):
    from plank.client.window import main

    window = person.window
    person.pc.write({"M3.ipt": b"m3"}, "Bolts")
    person.do(window.refresh)

    def slow(workspace, server, project, work):
        window._to_show.put(lambda: window.tree.selection_set("folder:Bolts"))
        while True:
            time.sleep(0.01)
            work.moved(0)

    monkeypatch.setattr(main, "get_status", slow)
    assert "Stopped" not in person.do(window.refresh)
    assert window.headline["text"] == "Bolts" and window.tree.selection() == ("folder:Bolts",)


def test_choosing_one_project_as_the_cad_folder(person, monkeypatch):
    from plank.client.window import main

    window, robot = person.window, person.pc.workspace / "27ABC Robot"
    asked = []

    def answer(_title, words, **_):
        asked.append(words)
        return answers.pop()

    monkeypatch.setattr(main.filedialog, "askdirectory", lambda **_: str(robot))
    monkeypatch.setattr(main.messagebox, "askyesnocancel", answer)
    answers = [False, True, None]
    assert window._ask_workspace() is None  # Cancel
    assert window._ask_workspace() == person.pc.workspace.resolve()
    assert "looks like a single project" in asked[0] and len(asked) == 2


def test_a_top_assembly_outside_the_project_is_asked_again(person, monkeypatch, tmp_path):
    from plank.client.window import main

    robot = person.pc.workspace.resolve() / FOLDER
    chosen, told = ["", str(robot / "Sub" / "Top.iam"), str(tmp_path / "Other.iam")], []
    monkeypatch.setattr(main.filedialog, "askopenfilename", lambda **_: chosen.pop())
    monkeypatch.setattr(main.messagebox, "showinfo", lambda _title, words, **_: told.append(words))
    assert person.window._ask_top(robot) == "Sub/Top.iam"
    assert len(told) == 1 and "not in" in told[0]
    assert person.window._ask_top(robot) is None  # Cancel


def test_every_button_explains_itself(person):
    from plank.client.window.main import HELP

    assert HELP.keys() == person.window.buttons.keys()
    assert person.window._why_not().keys() <= HELP.keys()


def test_plank_notes_in_a_project_folder_are_not_pushed(person):
    """They are left there when someone once chose a single project as the CAD folder."""
    person.pc.write({".plank/robot.json": b"{}"})
    person.do(person.window.refresh)
    assert person.rows().keys() == ROBOT.keys()


def test_signing_in(person, lab):
    def fill_in(token):
        def answer(dialog):
            assert dialog.read() is None  # nothing filled in yet
            dialog.server.delete(0, "end")
            dialog.server.insert(0, f"127.0.0.1:{lab.port}/")
            dialog.token.insert(0, token)
            return dialog.read()

        return answer

    before = load_sign_in()
    person.answers["SignInDialog"] = fill_in("wrong")
    assert "Log: " in person.do(person.window.sign_in)
    assert load_sign_in() == before  # a wrong token does not replace one that works
    person.answers["SignInDialog"] = fill_in(lab.token("Cleo", Role.DESIGNER))
    person.do(person.window.sign_in)
    assert person.window.account["text"] == "Signed in as Cleo"
    assert load_sign_in().token not in person.pc.log()
