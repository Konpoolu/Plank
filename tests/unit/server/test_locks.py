"""Check-out, and restoring an old version."""

import pytest
from people import Person
from test_files import FILES, Pusher

from plank.server.api.accounts import Role

TOP, PLATE = FILES
CHANGED = FILES | {TOP: b"top 2"}


@pytest.fixture
def dev(app, designer):
    pusher = Pusher(app, designer)
    pusher.create()
    assert pusher.push(FILES).status_code == 200
    return pusher


@pytest.fixture
def eve(app, admin, dev):
    return Pusher(app, Person(app, "Eve", Role.DESIGNER))


def locks(pusher):
    return {lock["path"]: lock["person"] for lock in pusher.ask("GET", "/api/projects/robot/locks").json()}


def undo(pusher, *paths):
    return pusher.ask("POST", "/api/projects/robot/undo-check-out", json={"paths": paths})


def restore(pusher, version, base):
    body = {"base_version": base, "message": "back"}
    return pusher.ask("POST", f"/api/projects/robot/versions/{version}/restore", json=body)


def test_changing_a_file_needs_a_check_out(dev):
    for files in (CHANGED, {TOP: b"top"}):  # changed, and removed
        for step in (dev.check, dev.push):
            reply = step(files, "v0001")
            assert reply.status_code == 409 and reply.json()["code"] == "not_checked_out"
    assert dev.latest() == "v0001"


def test_a_new_file_needs_none(dev):
    assert dev.push(FILES | {"New.ipt": b"new"}, "v0001").status_code == 200


def test_a_push_ends_the_check_out_of_what_it_changed(dev):
    assert dev.check_out(TOP, PLATE).status_code == 204
    assert dev.push(CHANGED, "v0001").status_code == 200
    assert locks(dev) == {PLATE: "Dev"}


def test_a_file_locked_by_someone_else(dev, eve):
    assert eve.check_out(TOP.lower()).status_code == 204
    assert eve.check_out(TOP).status_code == 204  # asking twice is fine
    both = dev.check_out(PLATE, TOP)
    assert both.status_code == 409 and both.json()["code"] == "locked" and "Eve" in both.json()["files"][0]
    assert list(locks(dev).values()) == ["Eve"]  # all or nothing
    for step in (dev.check, dev.push):
        assert step(CHANGED, "v0001").json()["code"] == "locked"
    undo(dev, TOP)  # only gives back one's own
    assert list(locks(dev).values()) == ["Eve"]
    undo(eve, TOP)
    assert dev.check_out(TOP).status_code == 204


def test_nobody_starts_from_an_old_file(dev, eve):
    dev.check_out(TOP)
    dev.push(CHANGED, "v0001")
    reply = eve.check_out(TOP, base="v0001")
    assert reply.status_code == 409 and reply.json()["code"] == "stale_base"
    assert eve.check_out(PLATE, base="v0001").status_code == 204  # this one did not change
    assert eve.check_out(TOP, base="v0002").status_code == 204
    assert eve.check_out("Unknown.ipt", base="v0002").status_code == 404


def test_an_admin_releases_a_lock(dev, eve, admin, designer, caplog):
    caplog.set_level("INFO")
    eve.check_out(TOP)
    assert "Eve" in admin.page.get("/locks").text
    form = {"project": "robot", "path": TOP}
    assert designer.page.post("/locks/release", data=form).status_code == 403
    assert admin.page.post("/locks/release", data=form).status_code == 303
    assert admin.page.post("/locks/release", data=form).status_code == 404
    assert "Nothing is reserved" in admin.page.get("/locks").text
    assert "Ada released a file of robot that Eve had checked out" in caplog.text
    # Eve's work is not lost, but she cannot push it over somebody else's
    dev.check_out(TOP)
    assert eve.push(CHANGED, "v0001").json()["code"] == "locked"


def test_restore_makes_a_new_version_and_changes_no_old_one(dev):
    dev.check_out(TOP, PLATE)
    dev.push({TOP: b"top 2", "New.ipt": b"new"}, "v0001")
    reply = restore(dev, "v0001", "v0002")
    assert reply.json()["version"] == "v0003"
    old, middle, new = (
        dev.ask("GET", f"/api/projects/robot/versions/{v}/manifest").json()
        for v in ("v0001", "v0002", "v0003")
    )
    assert new["files"] == old["files"] != middle["files"]
    assert new["base_version"] == "v0002" and old["base_version"] is None
    assert restore(dev, "v0001", "v0002").json()["version"] == "v0003"  # a lost reply, asked again
    assert restore(dev, "v0001", "v0003").json()["code"] == "same_files"


def test_restore_brings_back_the_top_assembly_and_libraries(dev):
    """Versions can have the same files and still not be the same design."""
    two = FILES | {"Other.iam": b"other"}
    assert dev.push(two, "v0001").json()["version"] == "v0002"
    assert dev.release(two, "v0002", top_assembly="Other.iam").json()["version"] == "v0003"
    assert restore(dev, "v0002", "v0003").json()["version"] == "v0004"
    sent = dev.ask("GET", "/api/projects/robot/versions/v0004/manifest").json()
    assert sent["top_assembly"] == TOP


def test_restore_respects_others(dev, eve):
    dev.check_out(TOP)
    dev.push(CHANGED, "v0001")
    assert restore(dev, "v0001", "v0001").json()["code"] == "stale_base"
    eve.check_out(TOP, base="v0002")
    assert restore(dev, "v0001", "v0002").json()["code"] == "locked"
    assert restore(dev, "v0009", "v0002").status_code == 404
    assert dev.latest() == "v0002"
