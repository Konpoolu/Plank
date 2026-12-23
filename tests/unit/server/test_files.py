"""Storing files and releasing versions."""

import errno
import hashlib
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from people import Person, browser

from plank.server.api.accounts import Role, TokenKind
from plank.server.files import store as store_module
from plank.server.files import versions
from plank.server.files.store import FileStore
from plank.shared.manifest import Manifest


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Pusher:
    """A program that pushes {path: contents} for someone, one request at a time."""

    def __init__(self, app, person, project="robot", folder="27ABC Robot"):
        self.http, self.headers = browser(app), person.token()
        self.project, self.folder = project, folder

    def ask(self, method, address, **options):
        return self.http.request(method, address, headers=self.headers, **options)

    def create(self, kind="design"):
        body = {"id": self.project, "folder": self.folder, "kind": kind}
        return self.ask("POST", "/api/projects", json=body)

    def body(self, contents, base=None, **changes):
        listed = [{"path": p, "size": len(d), "sha256": sha(d)} for p, d in contents.items()]
        top = next((p for p in contents if p.endswith(".iam")), None)
        manifest = {"project": self.project, "folder": self.folder, "base_version": base, "files": listed,
                    "top_assembly": top}  # fmt: skip
        return {"manifest": manifest | changes, "message": "test"}

    def check(self, contents, base=None, **changes):
        body = self.body(contents, base, **changes)
        return self.ask("POST", f"/api/projects/{self.project}/check", json=body)

    def upload(self, data, name=None):
        return self.ask("PUT", f"/api/files/{name or sha(data)}", content=data)

    def release(self, contents, base=None, **changes):
        body = self.body(contents, base, **changes)
        return self.ask("POST", f"/api/projects/{self.project}/versions", json=body)

    def check_out(self, *paths, base="v0001"):
        body = {"paths": paths, "base_version": base}
        return self.ask("POST", f"/api/projects/{self.project}/check-out", json=body)

    def push(self, files, base=None):
        for data in files.values():
            assert self.upload(data).status_code == 204
        return self.release(files, base)

    def latest(self):
        return {p["id"]: p["latest"] for p in self.ask("GET", "/api/projects").json()}[self.project]


FILES = {"27ABC-000 Robot.iam": b"top", "Arm/27ABC-100-001 Plâte été.ipt": b"plate" * 1000}


@pytest.fixture
def dev(app, designer):
    pusher = Pusher(app, designer)
    assert pusher.create().status_code == 200
    return pusher


def test_push_and_read_back(dev):
    assert dev.check(FILES).json()["missing"] == sorted(map(sha, FILES.values()))
    reply = dev.push(FILES)
    assert reply.status_code == 200
    assert (reply.json()["version"], reply.json()["pushed_by"], reply.json()["files"]) == ("v0001", "Dev", 2)
    sent = dev.ask("GET", "/api/projects/robot/versions/v0001/manifest").content
    manifest = Manifest.model_validate_json(sent)
    got = {f.path: dev.ask("GET", f"/api/files/{f.sha256}").content for f in manifest.files}
    assert got == FILES


def test_only_new_contents_are_asked_for(dev):
    dev.push(FILES)
    changed = FILES | {"27ABC-000 Robot.iam": b"top 2", "Copy.ipt": b"plate" * 1000}
    dev.check_out("27ABC-000 Robot.iam")
    assert dev.check(changed, "v0001").json()["missing"] == [sha(b"top 2")]


def test_nothing_is_visible_before_the_release(dev, programmer, app):
    """Stopped after each stage, a push leaves no trace for readers, and can then be run again."""

    def nothing_visible():
        assert dev.latest() is None
        assert dev.ask("GET", "/api/projects/robot/versions").json() == []
        assert dev.ask("GET", "/api/projects/robot/versions/v0001/manifest").status_code == 404
        for data in FILES.values():
            assert dev.ask("GET", f"/api/files/{sha(data)}").status_code == 404

    nothing_visible()
    dev.check(FILES)
    nothing_visible()
    for data in FILES.values():
        dev.upload(data)
        nothing_visible()
    assert dev.check(FILES).json()["missing"] == []
    assert dev.push(FILES).status_code == 200
    assert dev.latest() == "v0001"


def test_a_stop_inside_the_release_leaves_nothing(dev, app, monkeypatch):
    """_start_job runs last, after every row has been written."""

    def power_cut(*_):
        raise RuntimeError("stopped here")

    with monkeypatch.context() as patch:
        patch.setattr(versions, "_start_job", power_cut)
        reply = dev.push(FILES)
    assert reply.status_code == 500 and "server log" in reply.json()["message"]
    assert dev.latest() is None
    with app.state.db.read() as con:
        assert con.execute("SELECT count(*) FROM version_files").fetchone()[0] == 0
    assert dev.release(FILES).json()["version"] == "v0001"


def test_a_release_without_all_files_is_refused(dev):
    dev.upload(b"top")
    reply = dev.release(FILES)
    assert reply.status_code == 409 and reply.json()["code"] == "files_missing"
    assert reply.json()["files"] == ["Arm/27ABC-100-001 Plâte été.ipt"]
    assert dev.latest() is None


def test_the_server_checks_the_hash_itself(dev, app, settings):
    reply = dev.upload(b"damaged", name=sha(b"good"))
    assert reply.status_code == 422 and reply.json()["code"] == "damaged"
    assert not app.state.store.path(sha(b"good")).exists()
    assert list((settings.file_folder / "incoming").iterdir()) == []


@pytest.mark.parametrize("name", ["..", "../x", "A" * 64, "a" * 63, "a" * 65, "%2e%2e%2fplank.sqlite3"])
def test_a_hash_is_never_a_path(dev, name):
    assert dev.ask("PUT", f"/api/files/{name}", content=b"x").status_code in (404, 405, 422)
    assert dev.ask("GET", f"/api/files/{name}").status_code in (303, 404, 422)


def test_the_server_measures_sizes_itself(dev):
    dev.upload(b"top")
    wrong = [{"path": "a.iam", "size": 2, "sha256": sha(b"top")}]
    reply = dev.release({}, files=wrong, top_assembly="a.iam")
    assert reply.status_code == 409 and dev.latest() is None


BAD_PATHS = ["../a.iam", "/a.iam", "C:/a.iam", "x/../a.iam", "a\\b.iam", "nul.iam", "a.iam."]


@pytest.mark.parametrize("path", BAD_PATHS)
def test_bad_paths_are_refused(dev, path):
    assert dev.push({path: b"x"}).status_code == 422


def test_names_that_windows_cannot_tell_apart_are_refused(dev):
    reply = dev.push({"Plate.iam": b"1", "plate.iam": b"2"})
    assert reply.status_code == 422 and "listed twice" in reply.json()["message"]
    reply = dev.push({"a.iam": b"1", "A.IAM/b.ipt": b"2"})
    assert reply.json()["code"] == "file_and_folder"


def test_a_stale_base_is_refused(dev, app, admin):
    other = Pusher(app, Person(app, "Eve", Role.DESIGNER))
    dev.push(FILES)
    assert other.push(FILES | {"New.ipt": b"new"}, "v0001").json()["version"] == "v0002"
    for base in ("v0001", None, "v0009"):
        for step in (dev.check, dev.release):
            reply = step(FILES | {"Mine.ipt": b"new"}, base)
            assert reply.status_code == 409 and reply.json()["code"] == "stale_base"
    assert "Eve released v0002" in reply.json()["message"]
    own = other.release(FILES | {"Mine.ipt": b"new"}, "v0001")  # such as after a reply that was lost
    assert "You released v0002 of" in own.json()["message"]
    assert dev.latest() == "v0002"


def test_only_one_of_many_pushes_at_the_same_moment_succeeds(dev):
    pushes = [FILES | {"Part.ipt": b"from %d" % i} for i in range(8)]
    for files in pushes:
        for data in files.values():
            dev.upload(data)
    start = threading.Barrier(len(pushes))

    def release(files):
        start.wait()
        return dev.release(files).status_code

    with ThreadPoolExecutor(len(pushes)) as threads:
        codes = sorted(threads.map(release, pushes))
    assert codes == [200] + [409] * 7
    assert len(dev.ask("GET", "/api/projects/robot/versions").json()) == 1


def test_the_same_push_again_is_not_a_conflict(dev, app, admin):
    """The release worked but its reply was lost. The client runs the push again."""
    first = dev.push(FILES).json()
    assert dev.check(FILES).json() == {"missing": []}
    assert dev.release(FILES).json() == first
    # Someone else with the same files really is out of date
    other = Pusher(app, Person(app, "Eve", Role.DESIGNER))
    assert other.release(FILES).status_code == 409


def test_released_versions_cannot_change(dev, app):
    dev.push(FILES)
    for statement in (
        "UPDATE versions SET message = 'x'",
        "DELETE FROM versions",
        "UPDATE version_files SET size = 1",
        "DELETE FROM version_files",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="never change"), app.state.db.write() as con:
            con.execute(statement)


def test_a_full_disk(dev, app, monkeypatch, settings):
    usage = store_module.shutil.disk_usage(settings.data_folder)
    with monkeypatch.context() as patch:
        patch.setattr(store_module.shutil, "disk_usage", lambda _: usage._replace(free=1_000_000_100))
        assert dev.upload(b"x" * 100).status_code == 204
        reply = dev.upload(b"x" * 101)
        assert reply.status_code == 507 and "disk is full" in reply.json()["message"]

    def open_full(upload):
        upload._file = Full()
        return upload

    with monkeypatch.context() as patch:  # the disk fills up while the file is being written
        patch.setattr(store_module.Upload, "__enter__", open_full)
        assert dev.upload(b"y").status_code == 507
    assert list((settings.file_folder / "incoming").iterdir()) == []
    assert dev.push(FILES).status_code == 200


class Full:
    def write(self, _):
        raise OSError(errno.ENOSPC, "No space left on device")

    def close(self):
        pass


def test_left_overs_of_a_crash_are_removed(settings):
    store = FileStore(settings.file_folder)
    upload = store.receive(sha(b"x"), 1)
    upload.__enter__().write(b"half")
    upload._file.close()  # the program died here
    FileStore(settings.file_folder)
    assert list((settings.file_folder / "incoming").iterdir()) == []


def test_an_empty_file_after_a_power_cut_counts_as_missing(dev, app):
    dev.push(FILES)
    app.state.store.path(sha(b"top")).write_bytes(b"")
    assert dev.check(FILES, "v0001").json()["missing"] == [sha(b"top")]
    dev.upload(b"top")
    assert dev.check(FILES, "v0001").json()["missing"] == []


def test_projects_and_folders_are_unique_as_on_windows(dev, app, designer):
    assert Pusher(app, designer, "ROBOT", "Other").create().status_code == 409
    assert Pusher(app, designer, "other", "27abc robot").create().status_code == 409
    assert Pusher(app, designer, "other", ".plank").create().status_code == 400
    assert Pusher(app, designer, "other", "a/b").create().status_code == 422


def test_a_push_must_match_its_project(dev, app, designer):
    library = Pusher(app, designer, "parts", "Parts")
    library.create("library")
    library.push({"Bolt.ipt": b"bolt"})
    assert dev.push(FILES).status_code == 200
    for changes, code in [
        ({"project": "parts"}, "wrong_project"),
        ({"folder": "Other"}, "wrong_project"),
        ({"top_assembly": None}, "top_assembly"),
        ({"files": [], "top_assembly": None}, "no_files"),
        ({"libraries": [{"project": "parts", "version": "v0002"}]}, "no_version"),
        ({"libraries": [{"project": "nothing", "version": "v0001"}]}, "no_project"),
        ({"libraries": [{"project": "robot", "version": "v0001"}]}, "not_a_library"),
    ]:
        assert dev.release(FILES, "v0001", **changes).json()["code"] == code
    good = {"libraries": [{"project": "parts", "version": "v0001"}]}
    assert dev.release(FILES, "v0001", **good).json()["version"] == "v0002"


def test_who_may_see_and_download(dev, app, designer, programmer):
    dev.push(FILES)
    ai, pat = designer.token(TokenKind.AI), programmer.token()
    app.state.settings = app.state.settings.model_copy(
        update={"redaction": False}
    )  # with it on: test_mcp_redacted
    app.state.settings.ai_projects.append("robot")
    file = f"/api/files/{sha(b'top')}"
    for headers in (ai, pat):
        http = browser(app)
        assert http.get("/api/projects/robot/versions", headers=headers).status_code == 200
        assert http.get(file, headers=headers).status_code == 403
        assert http.put(file, headers=headers, content=b"top").status_code == 403


def test_file_names_are_not_logged(dev, caplog):
    caplog.set_level("DEBUG")
    dev.push(FILES)
    dev.push({"../Secret.iam": b"x"}, "v0001")
    logged = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("http"))
    assert "released robot v0001" in logged and "Plâte" not in logged and "Secret" not in logged


def test_a_lost_file_is_explained(dev, app):
    dev.push(FILES)
    app.state.store.path(sha(b"top")).unlink()
    reply = dev.ask("GET", f"/api/files/{sha(b'top')}")
    assert reply.status_code == 500 and reply.json()["code"] == "file_lost"
