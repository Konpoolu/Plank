"""The nightly backup, and bringing a server back from it."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime

import pytest
from test_files import FILES, Pusher, sha

from plank.server import __main__ as command
from plank.server.api.app import create_app
from plank.server.errors import Refused
from plank.server.files import backup
from plank.server.settings import ServerSettings


@pytest.fixture
def settings(tmp_path):
    """Replaces the one in conftest.py: this server has a backup folder."""
    (tmp_path / "drive").mkdir()
    return ServerSettings(
        data_folder=tmp_path / "server", public_url="http://testserver", backup_folder=tmp_path / "drive"
    )


@pytest.fixture
def pusher(app, designer, settings):
    pusher = Pusher(app, designer)
    pusher.create()
    assert pusher.push(FILES).status_code == 200
    backup.prepare(settings, same_disk=True)
    return pusher


@pytest.fixture
def new_server(settings, tmp_path):
    """An empty computer with the same backup drive."""
    return settings.model_copy(update={"data_folder": tmp_path / "new"})


class SameToken:
    """The person from before: their token was in the backup too."""

    def __init__(self, pusher):
        self._headers = pusher.headers

    def token(self):
        return self._headers


def stored(settings, data):
    return settings.file_folder / sha(data)[:2] / sha(data)


def saved(settings, data):
    return settings.backup_folder / "files" / sha(data)[:2] / sha(data)


def test_a_restored_server_is_the_same(pusher, settings, new_server):
    report = backup.back_up(settings)
    assert (report.files, report.copied) == (len(set(FILES.values())),) * 2
    backup.bring_back(new_server)
    again = Pusher(create_app(new_server), SameToken(pusher))
    assert again.latest() == "v0001"
    for data in FILES.values():
        assert again.ask("GET", f"/api/files/{sha(data)}").content == data
    old, new = (x.ask("GET", "/api/projects/robot/versions/v0001/manifest").text for x in (pusher, again))
    assert old == new
    assert again.push(FILES | {"New.ipt": b"new"}, "v0001").status_code == 200  # and it goes on working


def test_only_new_contents_are_copied_again(pusher, settings):
    backup.back_up(settings)
    assert backup.back_up(settings).copied == 0
    pusher.push(FILES | {"New.ipt": b"new"}, "v0001")
    report = backup.back_up(settings)
    assert (report.copied, report.bytes_copied) == (1, 3)


def test_files_of_an_unfinished_push_are_left_out(pusher, settings):
    pusher.upload(b"never released")
    backup.back_up(settings)
    assert not saved(settings, b"never released").exists()


def test_a_missing_drive_is_noticed(pusher, settings):
    (settings.backup_folder / backup.MARKER).unlink()  # the folder is there, but the drive is not
    with pytest.raises(Refused, match="not connected"):
        backup.back_up(settings)
    assert backup.snapshots(settings.backup_folder) == [] and backup.last_backup(settings) is None


def test_the_same_disk_is_refused(settings, app):
    with pytest.raises(Refused, match="same disk"):
        backup.prepare(settings)
    with pytest.raises(Refused, match="Set backup_folder"):
        backup.back_up(settings.model_copy(update={"backup_folder": None}))


def test_damage_is_repaired_from_the_other_side(pusher, settings):
    backup.back_up(settings)
    plate, top = b"plate" * 1000, b"top"
    saved(settings, plate).write_bytes(b"x" * len(plate))  # the same size: only the hash can tell
    stored(settings, top).write_bytes(b"pot")
    report = backup.back_up(settings)
    assert report.damaged == []
    assert saved(settings, plate).read_bytes() == plate and stored(settings, top).read_bytes() == top


def test_damage_everywhere_is_reported(pusher, settings, new_server):
    stored(settings, b"top").unlink()
    with pytest.raises(Refused, match="1 CAD files are damaged or missing") as refused:
        backup.back_up(settings)
    assert refused.value.files == [sha(b"top")]
    assert backup.last_backup(settings) is None  # the page keeps warning
    report = backup.bring_back(new_server)  # the rest can still be saved
    assert report.damaged == [sha(b"top")] and report.copied == report.files - 1


def test_an_interrupted_backup_is_no_backup(pusher, settings, monkeypatch):
    real = backup._copy_checked

    def cut(*arguments):
        if saved(settings, b"top").exists():
            raise OSError("the drive was unplugged")
        return real(*arguments)

    monkeypatch.setattr(backup, "_copy_checked", cut)
    with pytest.raises(OSError):
        backup.back_up(settings)
        backup.back_up(settings)
    assert backup.snapshots(settings.backup_folder) == []
    monkeypatch.setattr(backup, "_copy_checked", real)
    backup.back_up(settings)
    assert len(backup.snapshots(settings.backup_folder)) == 1


def test_a_restore_never_overwrites_a_server(pusher, settings):
    backup.back_up(settings)
    with pytest.raises(Refused, match="never overwrites"):
        backup.bring_back(settings)


def test_old_snapshots_are_deleted_and_can_be_chosen(pusher, settings, new_server, monkeypatch):
    monkeypatch.setattr(backup, "KEEP", 3)
    first = backup.back_up(settings).database
    source = settings.backup_folder / "databases" / first
    for day in range(1, 5):
        (source.parent / f"plank-2020010{day}-030000.sqlite3").write_bytes(source.read_bytes())
    pusher.push(FILES | {"New.ipt": b"new"}, "v0001")
    monkeypatch.setattr(backup, "now", lambda: datetime(2099, 1, 1))
    backup.back_up(settings)
    left = backup.snapshots(settings.backup_folder)
    assert left == ["plank-20990101-000000.sqlite3", first, "plank-20200104-030000.sqlite3"]
    with pytest.raises(Refused, match="not in"):
        backup.bring_back(new_server, "plank-20200101-030000.sqlite3")
    assert backup.bring_back(new_server, first).files == 2  # the version from before the last push


def test_admins_see_how_old_the_backup_is(pusher, settings, admin, designer):
    assert "There is no complete backup yet" in admin.page.get("/").text
    assert "Backup" not in designer.page.get("/").text
    backup.back_up(settings)
    page = admin.page.get("/").text
    assert "The last complete backup finished" in page and "Check that the backup drive" not in page


def test_the_commands(pusher, settings, new_server, tmp_path, capsys):
    def run(used, *arguments):
        file = tmp_path / "settings.json"
        file.write_text(used.model_dump_json(), encoding="utf-8")
        return command.main(["--settings", str(file), *arguments])

    assert run(settings, "backup") == 0
    assert "Backed up plank-" in capsys.readouterr().out
    assert run(new_server, "restore-backup") == 0
    assert "Restored plank-" in capsys.readouterr().out
    assert run(new_server, "restore-backup") == 1
    assert "never overwrites" in capsys.readouterr().err
    (settings.backup_folder / backup.MARKER).unlink()
    assert run(settings, "backup") == 1
    assert "drive is not connected" in capsys.readouterr().err


def test_the_files_of_a_waiting_proposal_are_saved_too(pusher, settings, new_server):
    """Without them, accepting the edit on the restored server asked a designer to push again."""
    edited, gone = b"edited by the host", b"of a proposal that was just rejected"
    stored(settings, edited).parent.mkdir(exist_ok=True)
    stored(settings, edited).write_bytes(edited)
    files = [
        {"path": "a.ipt", "before": "0" * 64, "after": sha(data), "size": len(data)}
        for data in (edited, gone)
    ]
    with closing(sqlite3.connect(settings.database_file)) as con:
        con.execute(
            "INSERT INTO proposals (project, base, operations, reason, person, by_ai, proposed_at,"
            " state, files) SELECT id, 1, '[]', 'x', 1, 0, '', 'ready', ? FROM projects",
            (json.dumps(files),),
        )
        con.commit()
    assert backup.back_up(settings).damaged == []
    backup.bring_back(new_server)
    assert stored(new_server, edited).read_bytes() == edited and not stored(new_server, gone).exists()
