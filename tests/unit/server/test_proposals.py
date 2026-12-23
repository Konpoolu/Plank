"""Proposed edits from proposing to accepting or rejecting, on the invented robot 27ABC (docs/edits.md).

Milestone 6 is done when an approved change appears as a proposed version, the original files' hashes are
unchanged, and a rejected proposal leaves nothing behind. The Windows host is played by `Host`.
"""

import hashlib
import re
from contextlib import contextmanager

import pytest
from people import Person, browser
from test_job_queue import JobLab

from plank.server.api import guard
from plank.server.api.accounts import Role, TokenKind
from plank.server.files.proposals import _whole_path
from plank.shared.edits import EditResult, SetProperty
from plank.shared.manifest import Manifest

PLATE = "27ABC-300/27ABC-300-001 Arm Plate.ipt"
ARM = "27ABC-300/27ABC-300 Arm.iam"
THICKER = {"op": "set_parameter", "file": PLATE, "name": "MOUNT_CAMERA_X", "value": "5", "unit": "in"}
DESCRIBED = {"op": "set_property", "file": PLATE, "name": "Description", "value": "Arm plate"}


PINNED = [{"project": "parts", "version": "v0001"}]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class EditLab(JobLab):
    """The robot pushed as demo v0001 and read, so that edits to it can be checked."""

    def __init__(self, settings, monkeypatch):
        super().__init__(settings, monkeypatch)
        self.pc = self.host()
        self.read("v0001")
        self.pat = Person(self.app, "Pat", Role.PROGRAMMER)

    def read(self, version):
        job = self.pc.claim()
        assert (job.type, job.version) == ("extract", version)
        assert self.pc.send(job, self.extraction(version)).status_code == 204

    def propose(self, *operations, person=None, base="v0001"):
        body = {"base_version": base, "reason": "camera moved", "operations": list(operations or [THICKER])}
        return (person or self.dev).page.post("/api/projects/demo/proposals", json=body)

    def proposed(self, *operations, **options) -> int:
        reply = self.propose(*operations, **options)
        assert reply.status_code == 201, reply.text
        return reply.json()["proposal"]

    def act(self, number, action, person=None):
        return (person or self.dev).page.post(f"/designs/demo/proposals/{number}/{action}")

    def page(self, number, person=None) -> str:
        reply = (person or self.dev).page.get(f"/designs/demo/proposals/{number}")
        assert reply.status_code == 200, reply.text
        return reply.text

    def apply(self, job, files: dict[str, bytes], read_back=("5 in",)):
        """What the host does: send each changed file, then the result."""
        before = {path: sha(self.files[path]) for path in files}
        for data in files.values():
            reply = self.pc.ask("PUT", f"/jobs/{job.id}/files/{sha(data)}", lease=job.lease_id, content=data)
            assert reply.status_code == 204, reply.text
        result = EditResult(
            lease_id=job.lease_id,
            files=[
                {"path": path, "before": before[path], "after": sha(data), "size": len(data)}
                for path, data in files.items()
            ],
            read_back=[{"operation": place, "value": value} for place, value in enumerate(read_back)],
        )
        return self.pc.ask("PUT", f"/jobs/{job.id}/edit-result", json=result.model_dump(mode="json"))

    def state(self, number):
        with self.db.read() as con:
            return con.execute("SELECT state FROM proposals WHERE id = ?", (number,)).fetchone()[0]

    def manifest(self, version):
        return self.dev.page.get(f"/api/projects/demo/versions/{version}/manifest").json()

    def stored(self, data: bytes) -> bool:
        return self.app.state.store.path(sha(data)).exists()


@pytest.fixture
def lab(settings, monkeypatch):
    return EditLab(settings, monkeypatch)


NEW_PLATE = b"the plate, 5 in"
CHECK_OUT = {"paths": [PLATE], "base_version": "v0001"}


def approved_job(lab, *operations):
    number = lab.proposed(*operations)
    assert lab.act(number, "approve").status_code == 303
    job = lab.pc.claim()
    assert job.type == "edit" and job.version == "v0001" and job.edit.proposal == number
    return number, job


# --- What milestone 6 must show ---


def test_an_approved_edit_becomes_a_version_and_the_pushed_files_stay(lab):
    number, job = approved_job(lab)
    original = lab.manifest("v0001")
    assert lab.apply(job, {PLATE: NEW_PLATE}).status_code == 204
    assert lab.state(number) == "ready"
    assert "5 in" in lab.page(number)
    # Nobody can pull the proposed version before it is accepted (rule 7)
    assert lab.dev.page.get(f"/api/files/{sha(NEW_PLATE)}").status_code == 404
    assert lab.act(number, "accept").status_code == 303
    assert lab.manifest("v0001") == original  # the pushed version never changes (rule 6)
    assert lab.stored(lab.files[PLATE])
    new = {f["path"]: f["sha256"] for f in lab.manifest("v0002")["files"]}
    assert new[PLATE] == sha(NEW_PLATE)
    assert all(new[path] == sha(data) for path, data in lab.files.items() if path != PLATE)
    assert lab.dev.page.get(f"/api/files/{sha(NEW_PLATE)}").status_code == 200
    history = lab.dev.page.get("/api/projects/demo/versions").json()[0]
    assert history["pushed_by"] == "Dev" and history["message"] == "Proposal 1 by Dev: camera moved"
    assert lab.jobs()["demo 2"] == ("queued", 0)  # the new version is read like every other


def test_a_rejected_edit_leaves_nothing_behind(lab):
    number, job = approved_job(lab)
    lab.apply(job, {PLATE: NEW_PLATE})
    assert lab.stored(NEW_PLATE)
    assert lab.act(number, "reject").status_code == 303
    assert not lab.stored(NEW_PLATE)
    assert lab.stored(lab.files[PLATE])
    assert [v["version"] for v in lab.dev.page.get("/api/projects/demo/versions").json()] == ["v0001"]
    with lab.db.read() as con:
        row = con.execute("SELECT state, manifest, files, read_back FROM proposals").fetchone()
    assert tuple(row) == ("rejected", None, None, None)
    assert lab.act(number, "accept").status_code == 409


def test_a_file_that_a_version_also_holds_is_kept_when_rejecting(lab):
    other = lab.files[ARM]  # the host sends contents that the version already has, under another name
    number, job = approved_job(lab)
    lab.apply(job, {PLATE: other})
    lab.act(number, "reject")
    assert lab.stored(other)


def test_rejecting_before_approval_needs_no_host(lab):
    number = lab.proposed()
    assert lab.act(number, "reject").status_code == 303
    assert lab.state(number) == "rejected"
    assert lab.pc.claim() is None


# --- Checks before anyone sees a proposal ---


@pytest.mark.parametrize(
    ("operation", "code"),
    [
        (THICKER | {"file": "27ABC-300/Missing.ipt"}, "no_file"),
        (THICKER | {"name": "NOT_THERE"}, "no_parameter"),
        (THICKER | {"unit": "deg"}, "wrong_unit"),
        (THICKER | {"unit": "text"}, "wrong_unit"),
        (THICKER | {"value": "1e3"}, "not_a_number"),
        (THICKER | {"value": "MOUNT_CAMERA_Y * 2"}, "not_a_number"),  # never an Inventor expression
        (THICKER | {"value": "500", "unit": "m"}, "too_large"),
        (THICKER | {"value": "4"}, "same_value"),  # 101.6 mm
        (
            {"op": "set_parameter", "file": ARM, "name": "MOTOR_ARM_PORT", "value": "2.5", "unit": "ul"},
            "breaks_convention",
        ),
        (
            {"op": "set_parameter", "file": ARM, "name": "MOTOR_ARM_PORT", "value": "5", "unit": "ul"},
            "same_value",
        ),
        (DESCRIBED | {"name": "Part Number", "value": "27ABC-300-001"}, "same_value"),
    ],
)
def test_bad_edits_are_refused_before_anyone_sees_them(lab, operation, code):
    reply = lab.propose(operation)
    assert reply.status_code == 422 and reply.json()["code"] == code
    with lab.db.read() as con:
        assert con.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0


def test_a_good_text_and_port_are_accepted(lab):
    port = {"op": "set_parameter", "file": ARM, "name": "MOTOR_ARM_PORT", "value": "6", "unit": "ul"}
    assert lab.propose(port, DESCRIBED).status_code == 201


def test_library_files_cannot_be_named(lab):
    library = lab.library.ask("GET", "/api/projects/parts/versions/v0001/manifest").json()["files"][0]["path"]
    reply = lab.propose(THICKER | {"file": library})
    assert reply.json()["code"] == "no_file"
    body = {"base_version": "v0001", "reason": "x", "operations": [THICKER]}
    assert lab.dev.page.post("/api/projects/parts/proposals", json=body).json()["code"] == "library"


def test_a_version_that_was_not_read_cannot_be_edited(lab):
    lab.push(Extra="x")
    assert lab.propose(base="v0002").json()["code"] == "not_read"


def test_too_many_open_proposals(lab, monkeypatch):
    monkeypatch.setattr("plank.server.files.proposals.MOST_OPEN_PER_PERSON", 2)
    lab.proposed()
    lab.proposed()
    assert lab.propose().status_code == 429


# --- Who may do what (decisions 70 and 71) ---


def test_a_programmer_proposes_but_cannot_decide(lab):
    number = lab.proposed(person=lab.pat)
    for action in ("approve", "reject", "accept"):
        assert lab.act(number, action, person=lab.pat).status_code == 403
    assert "Approve" not in lab.page(number, person=lab.pat)
    assert "Approve" in lab.page(number)


def test_no_token_decides_and_ai_tokens_propose_only_through_mcp(lab):
    number = lab.proposed()
    for kind in (TokenKind.FILES, TokenKind.AI):
        headers = lab.dev.token(kind)
        assert (
            browser(lab.app).post(f"/designs/demo/proposals/{number}/approve", headers=headers).status_code
            == 403
        )
    body = {"base_version": "v0001", "reason": "x", "operations": [THICKER]}
    # With redaction on, an AI tool's token works only at /api/mcp (decision 67)
    reply = browser(lab.app).post(
        "/api/projects/demo/proposals", json=body, headers=lab.dev.token(TokenKind.AI)
    )
    assert reply.status_code == 403
    files = browser(lab.app).post("/api/projects/demo/proposals", json=body, headers=lab.dev.token())
    assert files.status_code == 403  # a file manager's token cannot propose


def test_strangers_see_nothing(lab):
    number = lab.proposed()
    stranger = browser(lab.app)
    for address in ("/designs/demo/proposals", f"/designs/demo/proposals/{number}"):
        assert stranger.get(address).status_code in (303, 401)
    for action in ("approve", "reject", "accept"):
        assert stranger.post(f"/designs/demo/proposals/{number}/{action}").status_code in (303, 401)
    assert lab.state(number) == "proposed"
    assert stranger.post("/api/projects/demo/proposals", json={}).status_code == 401


def test_an_edited_file_may_be_larger_than_other_requests(lab, monkeypatch):
    # Found on the live server: a top assembly over 20 MB was refused with 413 before its route ran
    number, job = approved_job(lab)
    monkeypatch.setattr(guard, "LARGEST_BODY", 2000)  # the edit result itself stays below this
    assert lab.apply(job, {PLATE: b"x" * 5000}).status_code == 204
    assert lab.state(number) == "ready"


def test_a_stranger_cannot_send_an_edited_file(lab, monkeypatch):
    _, job = approved_job(lab)
    monkeypatch.setattr(guard, "LARGEST_BODY", 10)
    data = b"x" * 1000
    address = f"/api/host/jobs/{job.id}/files/{sha(data)}?lease={job.lease_id}"
    assert browser(lab.app).put(address, content=data).status_code == 401
    assert not lab.stored(data)


def test_a_form_from_another_site_is_refused(lab):
    number = lab.proposed()
    reply = lab.dev.page.post(
        f"/designs/demo/proposals/{number}/approve", headers={"origin": "https://evil.example"}
    )
    assert reply.status_code == 403
    assert lab.state(number) == "proposed"


def test_the_same_designer_may_approve_and_accept_their_own(lab):
    number, job = approved_job(lab)
    lab.apply(job, {PLATE: NEW_PLATE})
    assert lab.act(number, "accept").status_code == 303


# --- The form ---


def test_the_portal_form_proposes_one_edit(lab):
    form = {
        "kind": "set_parameter",
        "file": PLATE,
        "name": "MOUNT_CAMERA_X",
        "value": "5",
        "unit": "in",
        "reason": "x",
    }
    reply = lab.pat.page.post("/designs/demo/proposals", data=form)
    assert reply.status_code == 303 and reply.headers["location"] == "/designs/demo/proposals/1"
    bad = lab.pat.page.post("/designs/demo/proposals", data=form | {"name": "NOT_THERE"})
    assert bad.status_code == 422 and "no user parameter named NOT_THERE" in bad.text


def test_the_form_offers_the_design_s_parts_and_explains_its_problems(lab):
    page = lab.pat.page.get("/designs/demo/proposals").text
    offered = re.findall(r"<option>([^<]*)</option>", page.split('id="files"')[1].split("</datalist>")[0])
    assert PLATE in offered and ARM in offered
    assert all(path.endswith((".ipt", ".iam")) for path in offered)
    assert 'class="unit"' in page  # which the style sheet hides for a property
    form = {"kind": "set_property", "file": PLATE, "name": "Testing", "value": "x", "reason": "x"}
    bad = lab.pat.page.post("/designs/demo/proposals", data=form)
    assert bad.status_code == 422 and bad.text.count('class="problem"') == 1
    assert "A property must be one of: Part Number, Description, Stock Number, Vendor." in bad.text
    assert 'value="Testing"' in bad.text  # what was typed stays
    bad = lab.pat.page.post(
        "/designs/demo/proposals", data=form | {"name": "Description", "file": "Arm Plate"}
    )
    assert bad.status_code == 422 and "has no file Arm Plate. Give its path in the design" in bad.text


def test_text_from_a_proposal_is_shown_as_text(lab):
    number = lab.proposed(DESCRIBED | {"value": "<script>alert(1)</script>"})
    assert "<script>alert(1)" not in lab.page(number)


# --- Check-outs and newer versions (decisions 72 and 73) ---


def test_accepting_waits_for_a_check_out(lab):
    number, job = approved_job(lab)
    lab.apply(job, {PLATE: NEW_PLATE})
    assert lab.design.ask("POST", "/api/projects/demo/check-out", json=CHECK_OUT).status_code == 204
    reply = lab.act(number, "accept")
    assert reply.status_code == 409 and "reserved" in reply.text
    assert lab.state(number) == "ready"


def test_a_newer_version_that_left_the_file_alone_takes_the_edit(lab):
    number, job = approved_job(lab)
    lab.apply(job, {PLATE: NEW_PLATE})
    lab.push(Extra="x")
    assert lab.act(number, "accept").status_code == 303
    new = {f["path"]: f["sha256"] for f in lab.manifest("v0003")["files"]}
    assert new[PLATE] == sha(NEW_PLATE) and "Extra.ipt" in new


def test_a_newer_version_that_changed_the_file_makes_it_stale(lab):
    number, job = approved_job(lab)
    lab.apply(job, {PLATE: NEW_PLATE})
    lab.design.ask("POST", "/api/projects/demo/check-out", json=CHECK_OUT)
    lab.files = lab.files | {PLATE: b"someone else's plate"}
    lab.push()
    assert "out of date" in lab.page(number) or "cannot be accepted" in lab.page(number)
    reply = lab.act(number, "accept")
    assert reply.status_code == 409 and PLATE in reply.text
    assert lab.act(number, "reject").status_code == 303


def test_an_edit_that_is_out_of_date_is_not_sent_to_inventor(lab):
    """It was, and then nobody could accept what came back."""
    number = lab.proposed()
    lab.push(Extra="x")
    assert "out of date" not in lab.dev.page.get("/designs/demo/proposals").text
    lab.design.ask("POST", "/api/projects/demo/check-out", json=CHECK_OUT | {"base_version": "v0002"})
    lab.files = lab.files | {PLATE: b"someone else's plate"}
    lab.push(Extra="x")
    assert "cannot be accepted" in lab.page(number) and ">Approve<" not in lab.page(number)
    assert "out of date" in lab.dev.page.get("/designs/demo/proposals").text
    reply = lab.act(number, "approve")
    assert reply.status_code == 409 and PLATE in reply.text
    assert lab.act(number, "reject").status_code == 303


# --- The host's side ---


def test_the_host_must_change_exactly_the_named_files(lab):
    number, job = approved_job(lab)
    assert lab.apply(job, {ARM: b"another file"}).status_code == 422
    assert lab.apply(job, {PLATE: NEW_PLATE, ARM: b"another file"}).status_code == 422
    assert lab.state(number) == "approved"
    assert lab.apply(job, {PLATE: NEW_PLATE}).status_code == 204


def test_the_host_must_send_the_file_first(lab):
    number, job = approved_job(lab)
    result = {
        "lease_id": job.lease_id,
        "files": [{"path": PLATE, "before": sha(lab.files[PLATE]), "after": sha(b"never sent"), "size": 10}],
        "read_back": [],
    }
    assert lab.pc.ask("PUT", f"/jobs/{job.id}/edit-result", json=result).status_code == 409


def test_a_reading_job_cannot_send_files_or_an_edit_result(lab):
    lab.push(Extra="x")
    job = lab.pc.claim()
    assert job.type == "extract"
    data = b"x"
    assert (
        lab.pc.ask("PUT", f"/jobs/{job.id}/files/{sha(data)}", lease=job.lease_id, content=data).status_code
        == 409
    )


def test_an_edit_job_cannot_send_an_extraction(lab):
    number, job = approved_job(lab)
    assert lab.pc.send(job, lab.extraction("v0001")).status_code != 204
    assert lab.state(number) != "ready"


def test_a_failed_edit_shows_why_and_can_be_rejected(lab):
    number, job = approved_job(lab)
    lab.pc.fail(job, "Inventor closed")
    lab.pc.fail(lab.pc.claim(), "Inventor closed again")
    assert lab.state(number) == "failed"
    assert "Inventor closed again" in lab.page(number)
    assert lab.act(number, "reject").status_code == 303


def test_edits_come_before_readings(lab):
    lab.push(Extra="x")
    number = lab.proposed()
    lab.act(number, "approve")
    assert lab.pc.claim().type == "edit"
    assert lab.pc.claim().type == "extract"


def test_values_stay_out_of_the_log(lab, caplog):
    caplog.set_level("INFO")
    number, job = approved_job(lab, THICKER | {"value": "7.125"}, DESCRIBED | {"value": "Secret words"})
    lab.apply(job, {PLATE: NEW_PLATE}, read_back=("7.125 in", "Secret words"))
    lab.act(number, "accept")
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("plank"))
    assert "accepted edit 1 of demo as v0002" in text
    assert "7.125" not in text and "Secret" not in text and "camera moved" not in text


# --- Found in the bug hunt of 2026-12-21 ---


def test_a_folder_whose_name_grows_when_its_case_is_ignored(convention):
    """ "Groß" and "gross" are one name to Plank, and one is a letter longer."""
    manifest = Manifest(
        project="demo", folder="Groß", base_version=None, top_assembly="Top.iam",
        files=[{"path": "Top.iam", "size": 1, "sha256": "0" * 64}],
    )  # fmt: skip
    operation = SetProperty(op="set_property", file="Groß/Top.iam", name="Vendor", value="x")
    assert _whole_path(operation, manifest, convention).file == "Top.iam"


def test_a_name_without_its_folders_will_do_when_only_one_file_has_it(convention):
    paths = ["Arm/Plate.ipt", "Arm/OldVersions/Plate.ipt", "Arm/Pin.ipt", "Lift/Pin.ipt", "Arm/300 Arm.iam",
             "Lift/400 Lift.iam", "Lift/400 Lift.ipt"]  # fmt: skip
    manifest = Manifest(
        project="demo", folder="Robot", base_version=None, top_assembly=None,
        files=[{"path": path, "size": 1, "sha256": "0" * 64} for path in paths],
    )  # fmt: skip

    def found(file):
        operation = SetProperty(op="set_property", file=file, name="Vendor", value="x")
        return _whole_path(operation, manifest, convention).file

    assert found("plate.ipt") == "Arm/Plate.ipt"
    assert found("300 Arm") == "Arm/300 Arm.iam"  # as get_part's title names it
    assert found("400 Lift") == "400 Lift"  # an assembly and a part have it
    assert found("Pin.ipt") == "Pin.ipt"  # two have it: refused later, as before
    assert found("Lift/Plate.ipt") == "Lift/Plate.ipt"


def test_one_parameter_cannot_get_two_values(lab):
    """Only the last one would count, and the page would show both as done."""
    reply = lab.propose(THICKER, DESCRIBED, THICKER | {"value": "6", "file": PLATE.upper()})
    assert reply.json()["code"] == "twice" and "Operation 3: operation 1" in reply.json()["message"]
    assert lab.propose(THICKER, DESCRIBED).status_code == 201


def test_spaces_around_a_typed_number_do_not_matter(lab):
    form = {"kind": "set_parameter", "file": PLATE, "name": "MOUNT_CAMERA_X", "value": " 5 ", "unit": "in"}
    assert lab.pat.page.post("/designs/demo/proposals", data=form | {"reason": "x"}).status_code == 303


def test_a_push_released_while_an_edit_is_rejected_keeps_its_file(lab, monkeypatch):
    """A designer made the same change by hand, so the server already had the contents."""
    number, job = approved_job(lab)
    lab.apply(job, {PLATE: NEW_PLATE})
    assert lab.design.check_out(PLATE).status_code == 204
    real, committed = lab.db.write, []

    @contextmanager
    def write():
        with real() as con:
            yield con
        if not committed and lab.state(number) == "rejected":  # right after that is saved
            committed.append(None)
            files = lab.files | {PLATE: NEW_PLATE}
            committed[0] = lab.design.release(files, "v0001", libraries=PINNED)

    monkeypatch.setattr(lab.app.state.db, "write", write)
    lab.act(number, "reject")
    monkeypatch.undo()
    assert committed[0].status_code == 200, committed[0].text
    assert lab.stored(NEW_PLATE)
