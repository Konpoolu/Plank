"""A real client against a real server: pushing, pulling, and everything that can interrupt them."""

import getpass
import os
import stat
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from plank_lab import FOLDER, ROBOT, Pc

from plank.client import pull, push
from plank.client import server as client_server
from plank.client.home import SignIn, save_sign_in
from plank.client.progress import Progress
from plank.client.server import Server
from plank.client.workspace import Workspace
from plank.server.api.accounts import Role

PLATE = "27ABC-300/27ABC-300-001 Plâte été.ipt"
TOP = "27ABC-000 Robot.iam"
COPY = "27ABC-300/Copy of plate.ipt"
windows_only = pytest.mark.skipif(os.name != "nt", reason="Linux lets a program replace an open file")


# --- The normal day -----------------------------------------------------------------------------------


def test_a_pulled_version_equals_the_pushed_one(ana, ben):
    assert ben.files() == ana.files() == ROBOT


def test_changes_travel_both_ways(ana, ben):
    ben.write({TOP: b"top 2", "27ABC-400/New part.ipt": b"new", "27ABC-300/Copy of plate.ipt": None})
    status = ben.ok("status")
    assert (
        "changed  27ABC-000" in status
        and "new      27ABC-400/New" in status
        and "deleted  27ABC-300/Copy" in status
    )
    assert "v0002 with 5 files" in ben.ok("push", "-m", "second")
    assert "You have no changes" in ben.ok("status")
    assert "newer version" in ana.ok("status")
    assert "2 files updated, 1 removed" in ana.ok("pull")
    assert ana.files() == ben.files()
    history = ana.ok("history")
    assert history.index("v0002") < history.index("v0001") and "Ben" in history and "second" in history


def test_an_old_version_can_be_pulled(ana, ben):
    ana.write({TOP: b"top 2"})
    ana.ok("push", "-m", "second")
    ben.ok("pull")
    ben.ok("pull", "--version", "v0001")
    assert ben.files() == ROBOT
    ben.write({TOP: b"made from the old one"})
    assert "Ana released v0002" in ben.fails("push", "-m", "late")


def test_nothing_to_push_and_nothing_to_pull(ana):
    assert "nothing to push" in ana.ok("push", "-m", "again")
    assert "0 files updated" in ana.ok("pull")
    assert ana.lab.versions() == 1


def test_only_changed_contents_are_sent(ana, monkeypatch):
    sent = []
    upload = Server.upload
    monkeypatch.setattr(Server, "upload", lambda self, p, f, m: (sent.append(f.path), upload(self, p, f, m)))
    ana.write({TOP: b"top 2", "27ABC-400/Third copy.ipt": b"plate" * 50_000})
    ana.ok("push", "-m", "second")
    assert sent == [TOP]


def test_files_that_are_never_pushed(ana, ben):
    ana.write({"lock.LCK": b"", ".cachecad/state": b"x", "~$notes.ipt": b"x",
               "Real.ipt": b"real"})  # fmt: skip
    ana.ok("push", "-m", "second")
    ben.ok("pull")
    assert ben.files() == ROBOT | {"Real.ipt": b"real"}


def test_inventors_old_copies_travel_without_a_check_out(ana, ben):
    first = {"OldVersions/27ABC-000 Robot.0001.iam": b"1", "27ABC-300/oldversions/x.0007.ipt": b"7"}
    ana.write(first)
    ana.ok("push", "-m", "with old copies")  # also: the old copy of the top assembly is not taken for the top
    ben.ok("pull")
    assert ben.files() == ROBOT | first
    # At a save Inventor adds a copy and deletes the oldest
    ben.ok("check-out", "--file", TOP)
    ben.write({TOP: b"top 2", "OldVersions/27ABC-000 Robot.0001.iam": None,
               "OldVersions/27ABC-000 Robot.0002.iam": b"2",
               "27ABC-300/oldversions/x.0007.ipt": b"8"})  # fmt: skip
    assert "not checked out" not in ben.ok("status")
    ben.ok("push", "-m", "saved once", asks=True)  # fails if Plank has a question
    ana.ok("pull")
    assert ana.files() == ben.files()
    ana.write({PLATE: b"not checked out"})
    assert "did not check them out" in ana.fails("push", "-m", "x", asks=True)  # ordinary files still need it


def test_the_top_assembly_is_asked_for_when_unclear(lab):
    pc = Pc(lab, "Cy")
    pc.write({"Main.iam": b"a", "Other.iam": b"b"})
    pc.ok("create", "robot", "27ABC Robot")
    assert "--top" in pc.fails("push", "-m", "x")
    assert "not in" in pc.fails("push", "-m", "x", "--top", "Nothing.iam")
    pc.ok("push", "-m", "x", "--top", "main.IAM")
    assert pc.server.manifest("robot", "v0001").top_assembly == "Main.iam"
    pc.write({"Main.iam": b"a2"})
    pc.ok("push", "-m", "remembered")


# --- Nobody's work is lost ----------------------------------------------------------------------------


def both_change(ana, ben):
    ana.write({TOP: b"top from Ana", PLATE: b"plate from Ana", "Ana.ipt": b"ana"})
    ana.ok("push", "-m", "ana")
    ben.write({TOP: b"top from Ben", "Ben.ipt": b"ben"})


def test_a_conflicting_push_changes_nothing(ana, ben):
    both_change(ana, ben)
    before = ben.files()
    output = ben.fails("push", "-m", "ben")
    assert "Ana released v0002" in output and "Pull first" in output
    assert ben.files() == before and ana.lab.versions() == 2


def test_pull_then_keep_mine(ana, ben):
    both_change(ana, ben)
    output = ben.ok("pull", answers=("x", "m"))  # an unclear answer is asked again
    assert "both changed it" in output
    assert ben.files()[TOP] == b"top from Ben" and ben.files()[PLATE] == b"plate from Ana"
    assert ben.files()["Ben.ipt"] == b"ben" and ben.files()["Ana.ipt"] == b"ana"
    ben.ok("push", "-m", "ben")
    ana.ok("pull")
    assert ana.files() == ben.files()


def test_pull_then_take_theirs_saves_mine_outside_the_workspace(ana, ben):
    both_change(ana, ben)
    output = ben.ok("pull", answers=("t",))
    assert ben.files()[TOP] == b"top from Ana" and ben.files()["Ben.ipt"] == b"ben"
    assert ben.saved() == {TOP: b"top from Ben"} and "Plank saved copies" in output
    assert not any("saved copies" in str(p) for p in ben.workspace.rglob("*"))


def test_without_an_answer_nothing_is_touched(ana, ben):
    both_change(ana, ben)
    before = ben.files()
    assert "needs an answer" in ben.fails("pull")
    assert ben.files() == before


@pytest.mark.parametrize("mine, theirs, answer, left", [
    (None, b"theirs", "m", None), (None, b"theirs", "t", b"theirs"),
    (b"mine", None, "m", b"mine"), (b"mine", None, "t", None),
])  # fmt: skip
def test_one_deletes_what_the_other_changes(ana, ben, mine, theirs, answer, left):
    ana.write({PLATE: theirs})
    ana.ok("push", "-m", "ana")
    ben.write({PLATE: mine})
    ben.ok("pull", answers=(answer,))
    assert ben.files().get(PLATE) == left
    assert ben.saved() == ({PLATE.split("/")[1]: mine} if mine and answer == "t" else {})


def test_a_first_pull_into_a_folder_that_has_files(ana, lab):
    """The designer copied the robot by hand before using Plank."""
    pc = Pc(lab, "Cy")
    pc.write(ROBOT | {TOP: b"another top", "Mine.ipt": b"mine"})
    pc.ok("pull", "robot", "--take-theirs")
    assert pc.files() == ROBOT | {"Mine.ipt": b"mine"}
    assert pc.saved() == {TOP: b"another top"}


def test_a_file_changed_during_the_pull_is_not_replaced(ana, ben, monkeypatch):
    ana.write({TOP: b"top 2", PLATE: b"plate 2"})
    ana.ok("push", "-m", "second")
    download = pull._download_all

    def saved_meanwhile(*arguments):
        ben.write({TOP: b"saved meanwhile"})
        return download(*arguments)

    with monkeypatch.context() as patch:
        patch.setattr(pull, "_download_all", saved_meanwhile)
        assert "changed during the pull" in ben.fails("pull")
    assert ben.files() == ROBOT | {TOP: b"saved meanwhile"}
    ben.ok("pull", "--keep-mine")
    assert ben.files()[TOP] == b"saved meanwhile" and ben.files()[PLATE] == b"plate 2"


def save_during_the_changes(pc, files, monkeypatch, *, after):
    """Inventor saves `files` while the pull replaces its first file: just before that, or just after."""
    replace, done = pull._replace, []

    def replace_and_save(source, path):
        if not done and not after:
            pc.write(files)
        replace(source, path)
        if not done and after:
            pc.write(files)
        done.append(path)

    monkeypatch.setattr(pull, "_replace", replace_and_save)


def test_a_file_saved_while_others_are_replaced_is_kept(ana, ben, monkeypatch):
    ana.write({TOP: b"top 2", PLATE: b"plate 2"})
    ana.ok("push", "-m", "second")
    with monkeypatch.context() as patch:
        save_during_the_changes(ben, {PLATE: b"an hour of work"}, patch, after=False)
        assert "was left alone" in ben.fails("pull")
    assert ben.files()[PLATE] == b"an hour of work"
    ben.ok("pull", "--take-theirs")
    assert ben.files() == ana.files() and list(ben.saved().values()) == [b"an hour of work"]


def test_a_deleted_file_saved_while_others_are_replaced_is_kept(ana, ben, monkeypatch):
    ana.write({TOP: b"top 2", PLATE: None, COPY: None})
    ana.ok("push", "-m", "second")
    with monkeypatch.context() as patch:
        save_during_the_changes(ben, {COPY: b"an hour of work"}, patch, after=False)
        assert "was left alone" in ben.fails("pull")
    assert ben.files()[COPY] == b"an hour of work"


def test_a_save_right_after_the_replacement_is_noticed(ana, ben, monkeypatch):
    ana.write({TOP: b"top 2"})
    ana.ok("push", "-m", "second")
    with monkeypatch.context() as patch:
        save_during_the_changes(ben, {TOP: b"top 3"}, patch, after=True)  # as large as the new one
        ben.ok("pull")
    assert "changed  27ABC-000" in ben.ok("status")


@windows_only
def test_a_read_only_file_stops_a_pull_before_anything_changes(ana, ben):
    ana.write({TOP: b"top 2", PLATE: b"plate 2"})
    ana.ok("push", "-m", "second")
    file = ben.workspace / "27ABC Robot" / PLATE
    file.chmod(stat.S_IREAD)
    output = ben.fails("pull")
    assert "read-only" in output and PLATE in output
    file.chmod(stat.S_IWRITE)
    assert ben.files() == ROBOT
    ben.ok("pull")
    assert ben.files() == ana.files()


def test_a_disk_that_fills_up_while_files_are_replaced(ana, ben, monkeypatch):
    ana.write({"A.ipt": b"same", "B.ipt": b"same"})
    ana.ok("push", "-m", "second")

    def full(*_):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(pull.shutil, "copyfile", full)
        assert "No space left" in ben.fails("pull")
    ben.ok("pull")
    assert ben.files() == ana.files()


# --- What people type ---------------------------------------------------------------------------------


def test_a_long_message_is_refused_before_anything_is_checked_out(ana):
    ana.write({TOP: b"top 2"})
    assert "at most 500" in ana.fails("push", "-m", "x" * 501)
    assert ana.server.locks("robot") == []
    assert "at most 500" in ana.fails("restore", "--version", "v0001", "-m", "x" * 501)


def test_a_version_needs_its_whole_name(ana):
    for command in ("pull", "restore"):
        assert "look like v0003" in ana.fails(command, "--version", "3")


def test_the_top_assembly_can_be_typed_the_windows_way(lab):
    pc = Pc(lab, "Cy")
    pc.write({"sub/Main.iam": b"a", "sub/Other.iam": b"b"})
    pc.ok("create", "robot", "27ABC Robot")
    pc.ok("push", "-m", "first", "--top", "sub\\Main.iam")
    assert pc.server.manifest("robot", "v0001").top_assembly == "sub/Main.iam"


def test_a_newer_server_is_explained(ana, monkeypatch):
    """It sends a setting that this file manager does not have."""
    ask = Server._ask

    def newer(server, method, address, body=None):
        reply = ask(server, method, address, body)
        if address == "/api/convention":
            reply._content = reply.content.replace(b'"files":{', b'"files":{"new_setting":1,', 1)
            assert b"new_setting" in reply.content
        return reply

    monkeypatch.setattr(Server, "_ask", newer)
    assert "Update Plank on this PC" in ana.fails("status")


@pytest.mark.parametrize("token", ["plank_é", "", "two words"])
def test_a_damaged_token_is_explained(lab, monkeypatch, token):
    monkeypatch.setattr(getpass, "getpass", lambda _: token)
    assert "not a whole Plank token" in Pc(lab, "Cy").fails("sign-in", lab.address)


def test_discard_puts_files_back_and_saves_the_changes(ana):
    ana.write({TOP: b"a mistake", PLATE: None, "New.ipt": b"new"})
    ana.ok("discard", "--file", TOP, "--file", PLATE)
    assert ana.files() == ROBOT | {"New.ipt": b"new"}
    assert ana.saved() == {TOP: b"a mistake"}
    assert "no changes to discard" in ana.fails("discard", "--file", TOP)


# --- Interruptions ------------------------------------------------------------------------------------


class Interrupt(Exception):
    pass


def stop_at(monkeypatch, step):
    """The program dies when it begins this step."""
    show = Progress.step

    def begin(self, text, total=0):
        if text.startswith(step):
            raise Interrupt
        show(self, text, total)

    monkeypatch.setattr(Progress, "step", begin)


@pytest.mark.parametrize("step", ["Asking the server what it needs", "Sending", "Releasing"])
def test_a_push_stopped_before_each_step(ana, ben, monkeypatch, step):
    ana.write({TOP: b"top 2"})
    with monkeypatch.context() as patch:
        stop_at(patch, step)
        ana.fails("push", "-m", "second")
    assert ana.lab.versions() == 1
    assert "0 files updated" in ben.ok("pull") and ben.files() == ROBOT
    ana.ok("push", "-m", "second")
    ben.ok("pull")
    assert ben.files() == ana.files()


@pytest.mark.own_process
def test_the_server_dies_during_an_upload(ana, ben, lab, monkeypatch):
    big = os.urandom(5_000_000)
    ana.write({"Big.ipt": big, TOP: b"top 2"})
    moved, killed = Progress.moved, []

    def kill_half_way(self, size):
        moved(self, size)
        if self.done > 2_000_000 and not killed:
            killed.append(True)
            lab.kill()

    with monkeypatch.context() as patch:
        patch.setattr(Progress, "moved", kill_half_way)
        output = ana.fails("push", "-m", "big")
    assert killed and "cannot be reached" in output
    lab.start()
    assert lab.versions() == 1 and list((lab.settings.file_folder / "incoming").iterdir()) == []
    ana.ok("push", "-m", "big")
    ben.ok("pull")
    assert ben.files()["Big.ipt"] == big


def test_a_lost_reply_is_not_a_second_version(ana, monkeypatch):
    """The server released it, but this PC crashed before it heard so."""
    ana.write({TOP: b"top 2"})
    release = Server.release

    def crash_after(self, new):
        release(self, new)
        raise Interrupt

    with monkeypatch.context() as patch:
        patch.setattr(Server, "release", crash_after)
        ana.fails("push", "-m", "second")
    assert ana.lab.versions() == 2
    assert "Released robot v0002" in ana.ok("push", "-m", "second")
    assert ana.lab.versions() == 2 and "You have no changes" in ana.ok("status")


@pytest.mark.own_process
def test_the_server_dies_during_a_pull(ana, ben, lab, monkeypatch):
    # Far more than the 3 MB or so that still arrives on Linux after the server has died
    big = os.urandom(64_000_000)
    ana.write({"Big.ipt": big, TOP: b"top 2"})
    ana.ok("push", "-m", "big")
    moved, killed = Progress.moved, []

    def kill_half_way(self, size):
        moved(self, size)
        if self.done > 2_000_000 and not killed:
            killed.append(True)
            lab.kill()

    with monkeypatch.context() as patch:
        patch.setattr(Progress, "moved", kill_half_way)
        ben.fails("pull")
    assert killed and ben.files() == ROBOT
    lab.start()
    ben.ok("pull")
    assert ben.files() == ana.files()


def test_a_pull_stopped_between_two_files_can_be_finished(ana, ben, monkeypatch):
    ana.write({TOP: b"top 2", PLATE: b"plate 2", "27ABC-400/Empty.ipt": None})
    ana.ok("push", "-m", "second")
    replace, done = pull._replace, []

    def once(source, path):
        if done:
            raise Interrupt
        done.append(path)
        replace(source, path)

    with monkeypatch.context() as patch:
        patch.setattr(pull, "_replace", once)
        ben.fails("pull")
    assert ben.files() not in (ROBOT, ana.files())
    ben.ok("pull")  # asks nothing: none of this was Ben's own change
    assert ben.files() == ana.files()


def test_a_damaged_download_is_fetched_again_or_refused(ana, lab):
    stored = lab.settings.file_folder
    top = next(f for f in stored.rglob("*") if f.is_file() and f.read_bytes() == ROBOT[TOP])
    top.write_bytes(b"TOP ASSEMBLY")  # the same size, so only the hash can tell
    pc = Pc(lab, "Cy")
    output = pc.fails("pull", "robot")
    assert "arrives damaged" in output and TOP in output and "cannot be reached" not in output
    assert pc.files() == {}
    top.unlink()
    output = pc.fails("pull", "robot")
    assert "server lost this file" in output and TOP in output


def test_a_file_that_changes_while_it_is_sent(ana, monkeypatch):
    ana.write({TOP: b"top 2"})
    upload_all = push._upload_all

    def saved_meanwhile(*arguments):
        ana.write({TOP: b"saved meanwhile"})
        upload_all(*arguments)

    with monkeypatch.context() as patch:
        patch.setattr(push, "_upload_all", saved_meanwhile)
        assert "changed during the push" in ana.fails("push", "-m", "x")
        ana.write({TOP: b"tip 2"})
        patch.setattr(push, "_upload_all", lambda *a: (ana.write({TOP: b"tap 2"}), upload_all(*a)))
        assert "changed during the push" in ana.fails("push", "-m", "x")  # the same size this time
    assert ana.lab.versions() == 1
    ana.ok("push", "-m", "x")


@pytest.mark.own_process
def test_the_network_comes_back(ana, lab, monkeypatch):
    """A short fault is bridged without the designer noticing."""
    lab.kill()
    back = threading.Timer(0.05, lab.start)
    back.start()
    monkeypatch.setattr(client_server, "WAITS", (3, 3, 3))
    ana.ok("status")
    back.join()


# --- Two people at once -------------------------------------------------------------------------------


def test_simultaneous_pushes_from_the_same_base(ana, lab):
    """Six designers send different changes at the same moment. One version comes out, and it is whole."""
    people, plans = [Pc(lab, f"P{i}") for i in range(6)], []
    for person in people:
        person.ok("pull", "robot")
        person.write({"New.ipt": f"from {person.name}".encode()})  # a new file, which needs no check-out
        workspace, server = Workspace(person.workspace), person.server
        plans.append((person, workspace, server, push.start_push(workspace, server, "robot", Progress())))
    together = threading.Barrier(len(plans))

    def send(plan):
        person, workspace, server, started = plan
        together.wait()
        try:
            push.run_push(workspace, server, started, person.name, Progress())
            return person
        except push.Problem as problem:
            assert problem.code == "stale_base"

    with ThreadPoolExecutor(len(plans)) as threads:
        winners = [person for person in threads.map(send, plans) if person]
    assert len(winners) == 1 and lab.versions() == 2
    ana.ok("pull")
    assert ana.files() == winners[0].files()


def test_two_planks_in_one_workspace(ana):
    with Workspace(ana.workspace).alone():
        assert "already working" in ana.fails("status")
    ana.ok("status")


# --- Names, disks and open files ----------------------------------------------------------------------


@windows_only
def test_a_file_that_is_open_is_not_half_replaced(ana, ben):
    ana.write({TOP: b"top 2", PLATE: b"plate 2"})
    ana.ok("push", "-m", "second")
    with (ben.workspace / "27ABC Robot" / PLATE).open("rb"):
        output = ben.fails("pull")
        assert "close them in Inventor" in output and PLATE in output
        assert ben.files() == ROBOT  # not even the file that was not open
    ben.ok("pull")
    assert ben.files() == ana.files()


@windows_only
def test_a_file_nobody_else_may_read_stops_the_push(ana):
    ana.write({TOP: b"top 2"})
    hold = (
        "import ctypes, sys; k = ctypes.windll.kernel32; k.CreateFileW.restype = ctypes.c_void_p;"
        "h = k.CreateFileW(sys.argv[1], 0x80000000, 0, None, 3, 0, None); print(h, flush=True); input()"
    )
    path = str(ana.workspace / "27ABC Robot" / TOP)
    holder = subprocess.Popen(
        [sys.executable, "-c", hold, path], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    holder.stdout.readline()
    assert "in use by another program" in ana.fails("push", "-m", "x")
    holder.communicate(b"\n")
    ana.ok("push", "-m", "x")


def test_names_that_differ_only_in_capitals(ana, ben):
    if os.name != "nt":
        ana.write({"27abc-000 robot.IAM": b"two"})
        assert "cannot tell apart" in ana.fails("push", "-m", "x")
        return
    folder = ana.workspace / "27ABC Robot"
    (folder / TOP).rename(folder / TOP.lower())
    assert "You have no changes" in ana.ok("status")  # the same file to Windows
    ana.write({TOP.lower(): b"top 2"})
    ana.ok("push", "-m", "second")
    ben.ok("pull")
    assert ben.files() == ROBOT | {TOP: b"top 2"}


def test_a_full_disk_on_the_designers_pc(ana, ben, monkeypatch):
    ana.write({TOP: b"top 2"})
    ana.ok("push", "-m", "second")
    usage = pull.shutil.disk_usage(ben.workspace)
    with monkeypatch.context() as patch:
        patch.setattr(pull.shutil, "disk_usage", lambda _: usage._replace(free=1000))
        assert "Make space" in ben.fails("pull")
    assert ben.files() == ROBOT


# --- Signing in and messages --------------------------------------------------------------------------


@pytest.mark.own_process
def test_signing_in(lab, monkeypatch):
    pc = Pc(lab, "Cy")
    token = pc.sign_in.token
    pc.ok("sign-out")
    assert "not signed in" in pc.fails("projects")
    monkeypatch.setattr(getpass, "getpass", lambda _: token + "x")
    assert "not accepted" in pc.fails("sign-in", lab.address)
    monkeypatch.setattr(getpass, "getpass", lambda _: f" {token}\n")
    assert "as Cy" in pc.ok("sign-in", lab.address.removeprefix("http://") + "/")
    pc.ok("projects")
    for text in (pc.output, pc.log(), lab.log()):
        assert token.split(".")[1] not in text


def test_a_wrong_address_is_explained(lab):
    pc = Pc(lab, "Cy")
    pc.sign_in = SignIn(server="http://127.0.0.1:1", token="x")
    with pc._at_home():
        save_sign_in(pc.sign_in)
    assert "cannot be reached" in pc.fails("projects")


def test_a_programmer_cannot_take_cad_files(ana, lab):
    pat = Pc(lab, "Pat", Role.PROGRAMMER)
    assert "first" in pat.ok("history", "robot")
    assert "may not do that" in pat.fails("pull", "robot")
    assert pat.files() == {}


def test_a_surprise_never_ends_silently(ana, monkeypatch):
    def broken(*_):
        raise RuntimeError("inside story")

    monkeypatch.setattr(Workspace, "scan", broken)
    output = ana.fails("status")
    assert "unexpected problem" in output and "inside story" not in output
    assert "RuntimeError: inside story" in ana.log()


def test_a_missing_project_folder_never_deletes_the_project(ana):
    """Every file would count as deleted, and a push could then delete them for everyone."""
    folder = ana.workspace / "27ABC Robot"
    folder.rename(folder.with_name("Renamed"))
    assert "put it back" in ana.fails("push", "robot", "-m", "oops")
    assert "put it back" in ana.fails("status", "robot")
    assert ana.lab.versions() == 1
    ana.ok("pull", "robot")
    assert ana.files() == ROBOT


def test_a_new_project_reaches_the_server_with_its_first_push(ana, ben):
    ana.write({"M3.ipt": b"m3"}, "Bolts")
    ana.ok("create", "bolts", "Bolts", "--library")
    assert "bolts" not in ben.ok("projects")
    assert "already exists" in ana.fails("create", "bolts", "Bolts")
    ana.ok("push", "bolts", "-m", "first")
    assert "bolts" in ben.ok("projects")
    ben.ok("pull", "bolts")
    assert ben.files("Bolts") == {"M3.ipt": b"m3"}


# --- Found in the bug hunt of 2026-12-21 --------------------------------------------------------------


def test_a_folder_takes_the_name_of_a_file_that_is_gone(ana, ben):
    ana.write({"Notes": b"a file"})
    ana.ok("push", "-m", "a file")
    ben.ok("pull")
    ana.write({"Notes": None})
    ana.write({"Notes/today.txt": b"now a folder"})
    ana.ok("push", "-m", "a folder")
    ben.ok("pull")
    assert ben.files() == ana.files()
    ana.write({"Notes/today.txt": None})
    (ana.workspace / FOLDER / "Notes").rmdir()
    ana.write({"Notes": b"a file again"})
    ana.ok("push", "-m", "a file again")
    ben.ok("pull")
    assert ben.files() == ana.files()


def test_a_path_that_windows_does_not_take_is_said_before_anything_changes(ana, ben, monkeypatch):
    ana.write({TOP: b"top 2", "27ABC-400/New part.ipt": b"new"})
    ana.ok("push", "-m", "second")
    before = ben.files()
    longest = len(str(ben.workspace / FOLDER / "27ABC-400/New part.ipt"))
    monkeypatch.setattr(pull, "LONGEST_PATH", longest - 1)
    monkeypatch.setattr(pull, "long_paths_allowed", lambda: False)
    assert "folder with a short name" in ben.fails("pull") and ben.files() == before
    monkeypatch.setattr(pull, "long_paths_allowed", lambda: True)
    ben.ok("pull")
    assert ben.files() == ana.files()
