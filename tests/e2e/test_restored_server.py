"""The server comes back from a backup that is older than what designers have."""

import sqlite3
from contextlib import closing

import pytest
from plank_lab import ROBOT

from plank.server.files import backup

TOP = "27ABC-000 Robot.iam"
ARM = "27ABC-300/27ABC-300 Arm.iam"


@pytest.fixture
def go_back(lab, tmp_path):
    """Back up now; calling the result puts the server's database back to this moment."""

    def back_up():
        drive = tmp_path / "drive"
        drive.mkdir(exist_ok=True)
        settings = lab.settings.model_copy(update={"backup_folder": drive})
        backup.prepare(settings, same_disk=True)
        snapshot = drive / "databases" / backup.back_up(settings).database

        def restore():
            file = lab.settings.database_file
            with closing(sqlite3.connect(snapshot)) as old, closing(sqlite3.connect(file)) as live:
                old.backup(live)

        return restore

    return back_up


def test_a_lost_version_is_not_replaced_by_an_older_one(ana, ben, go_back):
    restore = go_back()
    ana.write({TOP: b"lost version", "New.ipt": b"new", ARM: None})
    ana.ok("push", "-m", "after the backup")
    restore()
    mine = ana.files()
    output = ana.ok("pull")
    assert "restored from an older backup" in output and ana.files() == mine
    assert "restored from" not in ana.ok("status")  # said once; from now on these are ordinary changes
    ana.ok("push", "-m", "again")
    ben.ok("pull")
    assert ben.files() == mine


def test_a_different_version_with_the_same_number(ana, ben, go_back):
    """After the restore, Ben releases a v0002 that is not the v0002 that Ana had."""
    restore = go_back()
    ana.write({TOP: b"Ana's v0002"})
    ana.ok("push", "-m", "after the backup")
    restore()
    ben.write({ARM: b"Ben's v0002"})
    ben.ok("push", "-m", "Ben")
    output = ana.ok("status")
    assert "restored from an older backup" in output and TOP in output and ARM in output
    ana.ok("discard", "--file", ARM)  # hers is the old one
    ana.ok("push", "-m", "again")
    ben.ok("pull")
    assert ben.files() == ana.files() == ROBOT | {TOP: b"Ana's v0002", ARM: b"Ben's v0002"}


def test_a_lost_library_version_is_not_asked_for(ana, go_back):
    ana.write({"M3.ipt": b"m3"}, "Bolts")
    ana.ok("create", "bolts", "Bolts", "--library")
    ana.ok("push", "bolts", "-m", "first")
    ana.ok("libraries", "robot", "--add", "bolts")
    ana.ok("push", "robot", "-m", "with bolts")
    restore = go_back()
    ana.write({"M3.ipt": b"m3 better"}, "Bolts")
    ana.ok("push", "bolts", "-m", "lost")
    ana.ok("push", "robot", "-m", "lost too")
    restore()
    ana.ok("status", "bolts")
    ana.ok("discard", "bolts", "--file", "M3.ipt")  # she goes on with the library that the server has
    ana.write({TOP: b"top 2"})
    ana.ok("push", "robot", "-m", "again")
    assert ana.server.manifest("robot", "v0003").libraries[0].version == "v0001"


def test_a_lost_choice_of_libraries_is_kept(ana, go_back):
    ana.write({"M3.ipt": b"m3"}, "Bolts")
    ana.ok("create", "bolts", "Bolts", "--library")
    ana.ok("push", "bolts", "-m", "first")
    restore = go_back()
    ana.ok("libraries", "robot", "--add", "bolts")
    ana.ok("push", "robot", "-m", "lost")
    restore()
    ana.ok("push", "robot", "-m", "again")
    assert ana.server.manifest("robot", "v0002").libraries[0].project == "bolts"


def test_everything_was_lost(ana, lab, go_back):
    with lab.db.write() as con:  # a backup from before the first push
        for trigger in ("versions_stay", "versions_are_kept", "version_files_stay", "version_files_are_kept"):
            con.execute(f"DROP TRIGGER {trigger}")
        con.execute("DELETE FROM version_files")
        con.execute("DELETE FROM versions")
    ana.ok("status")
    ana.ok("push", "-m", "first again")
    assert lab.versions() == 1 and ana.files() == ROBOT
