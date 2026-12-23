"""What designers see of check-out: the questions before a push, and restoring."""

from plank_lab import ROBOT

from plank.client.server import Server

TOP = "27ABC-000 Robot.iam"
ARM = "27ABC-300/27ABC-300 Arm.iam"
EMPTY = "27ABC-400/Empty.ipt"


def test_check_out_change_push(ana, ben):
    assert "checked out 1 file" in ana.ok("check-out", "--file", TOP)
    assert f"Ana          {TOP}" in ben.ok("status")
    assert "Ana, since" in ben.fails("check-out", "--file", TOP)
    ana.write({TOP: b"top 2"})
    ana.ok("push", "-m", "second", asks=True)  # nothing to ask
    assert "Checked out" not in ana.ok("status")


def test_a_folder_can_be_checked_out_and_given_back(ana):
    assert "3 files" in ana.ok("check-out", "--file", "27abc-300\\")
    assert "3 files" in ana.ok("undo-check-out", "--file", "27ABC-300")
    assert "none of these" in ana.fails("undo-check-out", "--file", "27ABC-300")
    assert "New files need no" in ana.fails("check-out", "--file", "Unknown.ipt")


def test_each_unexpected_change_is_a_question(ana, ben):
    ana.write({TOP: b"meant", ARM: b"re-saved by Inventor", EMPTY: None, "New.ipt": b"new"})
    assert "(not checked out)" in ana.ok("status")
    output = ana.ok("push", "-m", "second", asks=True, answers=("c", "y", "n", "n"))
    assert "Inventor may have re-saved" in output and "2 changed files stay on this PC" in output
    ben.ok("pull")
    assert ben.files() == ROBOT | {TOP: b"meant", "New.ipt": b"new"}
    assert ana.files()[ARM] == b"re-saved by Inventor"  # left out, not undone
    status = ana.ok("status")
    assert f"changed  {ARM}" in status and f"deleted  {EMPTY}" in status and TOP not in status
    ana.ok("discard", "--file", ARM, "--file", EMPTY)
    assert ana.files() == ben.files()


def test_leaving_everything_out_is_no_push(ana):
    ana.write({ARM: b"re-saved"})
    assert "nothing to push" in ana.ok("push", "-m", "x", asks=True, answers=("l",))
    assert "nothing to push" in ana.ok("push", "-m", "x", "--leave-out", ARM)
    assert "no changes to leave out" in ana.fails("push", "-m", "x", "--leave-out", TOP)
    assert ana.lab.versions() == 1


def test_without_an_answer_nothing_is_pushed(ana):
    ana.write({ARM: b"re-saved"})
    assert "needs an answer" in ana.fails("push", "-m", "x", asks=True)
    assert ana.lab.versions() == 1 and ana.server.locks("robot") == []


def test_a_change_to_a_file_someone_else_has(ana, ben):
    ben.ok("check-out", "--file", TOP)
    ana.write({TOP: b"from Ana", "New.ipt": b"new"})
    output = ana.fails("push", "-m", "x", asks=True, answers=("n",))
    assert "(Ben)" in output and "Stopped" in output and ana.lab.versions() == 1
    ana.ok("push", "-m", "x", asks=True, answers=("y",))
    assert ana.files()[TOP] == b"from Ana"
    ben.write({TOP: b"from Ben"})
    ben.ok("pull")
    ben.ok("push", "-m", "ben", asks=True)
    ana.ok("pull", answers=("t",))
    assert ana.files() == ben.files() and ana.saved() == {TOP: b"from Ana"}


def test_a_lost_reply_after_a_check_out(ana, monkeypatch):
    """The release also ended the check-out. Running the push again must not ask for a new one."""
    ana.write({TOP: b"top 2"})
    ana.ok("check-out", "--file", TOP)
    release = Server.release
    with monkeypatch.context() as patch:
        patch.setattr(Server, "release", lambda self, new: release(self, new) and 1 / 0)
        ana.fails("push", "-m", "second")
    assert "Released robot v0002" in ana.ok("push", "-m", "second", asks=True)
    assert ana.lab.versions() == 2


def test_restore(ana, ben):
    ana.write({TOP: b"a mistake", EMPTY: None})
    ana.ok("push", "-m", "second")
    assert "Ana released v0002" in ben.fails("restore", "--version", "v0001")
    ben.ok("pull")
    assert "v0003 now has the files of v0001" in ben.ok("restore", "--version", "v0001")
    for pc in (ana, ben):
        pc.ok("pull")
        assert pc.files() == ROBOT
    assert "Restored v0001" in ana.ok("history")
