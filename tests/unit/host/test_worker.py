"""The worker with real child processes, a small server and a pretended Inventor."""

import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from worker_lab import LIBRARY, ROBOT, Lab, sha

from plank.host import __main__ as main
from plank.host.extract import watchdog as watchdog_module
from plank.host.extract import worker as worker_module
from plank.host.sign_in import SignIn, save_sign_in
from plank.shared.schema import canonical_json


@pytest.fixture
def lab(tmp_path, fixtures, convention, gear_words):
    lab = Lab(tmp_path, fixtures, convention, gear_words)
    yield lab
    lab.close()


def test_a_push_becomes_an_extraction(lab):
    job = lab.push()
    manifest = lab.files[job.id].design.manifest
    lab.run_jobs()
    made = lab.extraction()
    assert (made.project, made.version, made.inventor_build) == ("robot", "v0001", "pretend")
    assert made.manifest_sha256 == manifest.sha256()
    arm = next(motor for motor in made.drives.motors if motor.name == "ARM")
    assert (arm.port, arm.ratio) == (5, 6) and "missing-file" in {v.rule for v in made.violations}
    assert lab.results[0] == canonical_json(made).encode()
    assert "reading the design in Inventor" in lab.steps
    assert any(s.job_id == "1" and s.inventor_running for s in lab.statuses)
    assert lab.started == ["read ok"] and lab.inventor_stopped()
    assert not (lab.workspace / ROBOT).exists() and (lab.workspace / LIBRARY).exists()


def test_a_part_with_a_failed_feature_is_a_violation(lab):
    lab.plan("broken")
    lab.push()
    lab.run_jobs()
    found = next(v for v in lab.extraction().violations if v.rule == "broken-feature")
    assert found.file == lab.extraction().top_assembly and "cannot compute 1 feature of" in found.message


def test_the_same_push_gives_the_same_bytes(lab):
    lab.push()
    lab.run_jobs()
    lab.push()
    lab.run_jobs()
    assert lab.results[0] == lab.results[1]


def test_old_versions_are_not_downloaded_and_equal_contents_only_once(lab):
    lab.push()
    lab.run_jobs()
    assert sha(b"an older one") not in lab.downloads
    assert lab.downloads[sha(b"not used")] == 1
    assert (lab.workspace / LIBRARY / "Spare/Copy.ipt").read_bytes() == b"not used"


def test_the_second_job_downloads_only_what_changed_in_the_library(lab):
    lab.push()
    lab.run_jobs()
    lab.downloads.clear()
    kept = {p: c for p, c in lab.library.items() if not p.startswith("Spare")}
    lab.push(2, library=kept | {"Spare/New.ipt": b"new"})
    lab.run_jobs()
    assert lab.failures == []
    in_library = {sha(c) for c in [*lab.library.values(), b"new"]}
    assert in_library & lab.downloads.keys() == {sha(b"new")}
    spare = [p.name for p in (lab.workspace / LIBRARY / "Spare").iterdir()]
    assert spare == ["New.ipt"]


def test_until_empty_works_through_the_queue_and_says_what_it_did(lab, capsys, monkeypatch):
    monkeypatch.setattr(main, "start_logging", lambda *_, **__: None)
    monkeypatch.setattr(main, "_only_one_worker", lambda: io.BytesIO())
    monkeypatch.setattr(main.signal, "signal", lambda *_: None)
    save_sign_in(lab.data, SignIn(server=lab.address, token=lab.token))
    lab.plan("ok", "refuse")
    lab.push(1)
    lab.push(2)
    assert main.run(lab.settings(), lab.reader, until_empty=True) == 0
    said = capsys.readouterr().out
    assert "robot v0001 was read" in said and "robot v0002 could not be read: Inventor" in said
    assert main.run(lab.settings(), lab.reader, until_empty=True) == 0
    assert "No design was waiting" in capsys.readouterr().out


# --- Inventor misbehaves ---


def test_a_hanging_inventor_is_ended_and_tried_once_more(lab):
    lab.plan("hang", "ok")
    lab.push()
    # Not shorter: with the tests on every core, Python may take seconds to start
    lab.run_jobs(time_limit_minutes=0.25)
    assert lab.started == ["read hang", "clean-up", "read ok"]
    assert len(lab.results) == 1 and lab.inventor_stopped()


def test_after_two_crashes_the_job_fails_and_inventor_is_tried_before_the_next_one(lab):
    lab.plan("crash", "crash", "will-not-start", "ok", "ok")
    lab.push(1)
    lab.push(2)
    lab.run_jobs()
    assert "stopped before it was finished" in lab.failures[0]
    assert lab.extraction().version == "v0002"
    reads = [line for line in lab.started if line != "clean-up"]
    assert reads == ["read crash", "read crash", "check will-not-start", "check ok", "read ok"]
    assert any(s.problem and "Start it by hand" in s.problem for s in lab.statuses)


def test_the_servers_second_attempt_is_tried_only_once(lab):
    lab.plan("crash", "ok")
    lab.push(attempt=2)
    lab.run_jobs()
    assert len(lab.failures) == 1 and lab.started[:2] == ["read crash", "clean-up"]


def test_a_clear_answer_is_not_tried_again(lab):
    lab.plan("refuse")
    lab.push()
    lab.run_jobs()
    assert lab.failures == ["Inventor could not read this version: it shows a message"]
    assert lab.started == ["read refuse"]


def test_no_jobs_are_taken_while_autodesk_is_signed_out(lab):
    lab.plan("signed-out", "signed-out")
    lab.push(1)
    lab.push(2)
    lab.run_jobs()
    assert lab.started == ["read signed-out", "check signed-out", "check ok", "read ok"]
    assert any(s.problem and "signed out" in s.problem and s.signed_in is False for s in lab.statuses)


def test_an_inventor_that_does_not_start_fails_only_one_version(lab):
    lab.plan("not-running", "not-running", "not-running", "ok", "ok")
    for number in (1, 2, 3):
        lab.push(number)
    lab.run_jobs()
    assert len(lab.failures) == 1 and len(lab.results) == 2
    assert lab.started[:4] == ["read not-running", "read not-running", "check not-running", "check ok"]
    assert any(s.problem and "did not start" in s.problem for s in lab.statuses)


def test_an_inventor_that_stops_while_reading_is_tried_once_more(lab):
    lab.plan("not-running", "ok")
    lab.push()
    lab.run_jobs()
    assert lab.failures == [] and lab.started == ["read not-running", "read ok"]


def test_notes_stay_until_the_inventor_they_name_is_closed(lab):
    fails = lab.folder / "clean-up fails"
    fails.touch()
    lab.plan("crash", "crash")
    lab.push(1)
    with lab.worker():
        lab.wait(lambda: lab.failures and any(s.problem for s in lab.statuses))
        assert (lab.data / "reading/notes.json").exists()
        assert [line for line in lab.started if line != "clean-up"] == ["read crash"]
        fails.unlink()
        lab.plan()
        lab.push(2)
        lab.wait(lambda: lab.results)
    assert lab.inventor_stopped()


def test_a_good_reading_is_kept_when_inventor_does_not_quit(lab, monkeypatch):
    monkeypatch.setattr(watchdog_module, "TIME_TO_QUIT", 1)
    lab.plan("quit-hangs")
    lab.push()
    lab.run_jobs()
    assert len(lab.results) == 1 and lab.started == ["read quit-hangs", "clean-up"]
    assert lab.inventor_stopped()


# --- The wrong files ---


@pytest.mark.parametrize("change, expected", [
    ({"sha256": "0" * 64}, "other contents"),
    ({"path": f"{LIBRARY}/Elsewhere/Example Motor.ipt"}, "not part of this version"),
])  # fmt: skip
def test_a_wrong_file_fails_the_job(lab, change, expected):
    motor = next(d for d in lab.reading["documents"] if d["path"].endswith("/Example Motor.ipt"))
    text = json.dumps(lab.reading)
    if "path" in change:
        lab.reading = json.loads(text.replace(motor["path"], change["path"]))
    else:
        motor |= change
    lab.save_reading()
    lab.push()
    lab.run_jobs()
    assert lab.results == [] and expected in lab.failures[0] and "Example Motor.ipt" in lab.failures[0]


def test_paths_are_written_as_they_were_pushed(lab):
    text = json.dumps(lab.reading).replace(f"{LIBRARY}/Electronics", "frc parts library/ELECTRONICS")
    lab.reading = json.loads(text)
    lab.save_reading()
    lab.push()
    lab.run_jobs()
    assert f"{LIBRARY}/Electronics/Motors/Example Motor.ipt" in {d.path for d in lab.extraction().documents}
    assert b"ELECTRONICS" not in lab.results[0]


def test_a_design_that_changed_while_it_was_read_fails(lab):
    lab.plan("change-file")
    lab.push()
    lab.run_jobs()
    assert lab.results == [] and "27ABC-000 Robot.iam' changed" in lab.failures[0]


# --- The server misbehaves ---


def test_a_damaged_download_is_fetched_again(lab):
    lab.damaged = 1
    lab.push()
    lab.run_jobs()
    assert len(lab.results) == 1 and max(lab.downloads.values()) == 2


def test_a_file_that_is_always_damaged_fails_the_job(lab):
    lab.damaged = 10_000
    lab.push()
    lab.run_jobs()
    assert "arrives damaged every time" in lab.failures[0] and lab.started == []


def test_the_worker_waits_for_a_server_that_is_away(lab):
    lab.away = True
    lab.push()
    with lab.worker():
        time.sleep(1)
        lab.away = False
        lab.wait(lambda: lab.results)


def test_a_server_that_restarts_during_a_job_gets_the_result_later(lab):
    def cut():
        lab.away = True
        lab.after_download = lambda: None

    lab.after_download = cut
    lab.push()
    with lab.worker():
        lab.wait(lambda: lab.away)
        time.sleep(1)
        lab.away = False
        lab.wait(lambda: lab.results)
    assert lab.failures == []


def test_a_result_the_server_has_no_space_for_is_sent_again(lab):
    lab.result_replies = [(507, "disk_full"), (499, "cut_off")]
    lab.push()
    lab.run_jobs()
    assert len(lab.results) == 1 and lab.started == ["read ok"]


def test_a_result_the_server_cannot_use_is_not_reported_again(lab):
    lab.result_replies = [(422, "bad_result")]
    lab.push(1)
    with lab.worker() as worker:
        lab.wait(lambda: worker.history)
        lab.push(2)
        lab.wait(lambda: lab.results)
    assert lab.failures == [] and lab.extraction().version == "v0002"
    assert worker.history[0] == "robot v0001 was read, but the server cannot use the result: invented reason"


def test_a_result_after_the_lease_ended_is_dropped(lab):
    lab.result_replies = [(409, "lease_lost")]
    lab.push()
    with lab.worker() as worker:
        lab.wait(lambda: worker.history)
    assert "was dropped" in worker.history[0] and lab.failures == lab.results == []


def test_heartbeats_go_on_while_the_server_works_on_the_result(lab):
    lab.result_seconds = 1
    lab.push()
    lab.run_jobs()
    assert lab.steps.count("sending the result") >= 4


def test_a_worker_older_than_the_server_stops_taking_jobs(lab, caplog):
    lab.newer = True
    for number in (1, 2, 3):
        lab.push(number)
    with lab.worker():
        lab.wait(lambda: any(s.problem and "different versions" in s.problem for s in lab.statuses))
        time.sleep(1)
        assert lab.claims == 1 and len(lab.jobs) == 2
    assert "taking no jobs for 60 minutes" in caplog.text


def test_it_goes_on_when_the_server_fits_again(lab, monkeypatch):
    monkeypatch.setattr(worker_module, "UNKNOWN_REPLY_WAIT", 0.5)
    lab.newer = True
    lab.push(1)
    with lab.worker():
        lab.wait(lambda: lab.claims == 1)
        lab.newer = False
        lab.push(2)
        lab.wait(lambda: lab.results)
        lab.wait(lambda: lab.statuses[-1].problem is None)


def test_files_it_cannot_read_do_not_fail_one_version_after_another(lab):
    for number in (1, 2):
        lab.push(number)
        newer = lab.files[str(number)].model_dump_json()[:-1] + ', "new_setting": 1}'
        lab.files[str(number)] = SimpleNamespace(model_dump_json=lambda text=newer: text)
    with lab.worker():
        lab.wait(lambda: any(s.problem and "different versions" in s.problem for s in lab.statuses))
        time.sleep(1)
    assert lab.claims == 1 and lab.failures == []


@pytest.mark.parametrize("during", ["downloading files", "reading the design in Inventor"])
def test_a_lost_lease_stops_the_job(lab, during):
    if during.startswith("down"):
        lab.after_download = lambda: setattr(lab, "lease_valid", False)
    lab.plan("hang")
    lab.push(1)
    with lab.worker() as worker:
        lab.wait(lambda: lab.started or not lab.lease_valid)
        lab.lease_valid = False
        lab.wait(lambda: worker.lease is None)
        lab.lease_valid, lab.after_download = True, lambda: None
        lab.plan()
        lab.push(2)
        lab.wait(lambda: lab.results)
    assert lab.failures == [] and lab.extraction().version == "v0002"
    assert lab.inventor_stopped()


def test_a_refused_token_is_explained_and_a_new_one_is_picked_up(lab, caplog):
    lab.token = "a-newer-token"
    lab.push()
    with lab.worker():
        lab.wait(lambda: "refused this PC's token" in caplog.text)
        save_sign_in(lab.data, SignIn(server=lab.address, token="a-newer-token"))
        lab.wait(lambda: lab.results)
    assert "a-newer-token" not in caplog.text and "host-token-for-tests" not in caplog.text


# --- The worker itself is stopped ---


def start_program(lab: Lab) -> subprocess.Popen:
    """The real program, in its own process, with the pretended Inventor."""
    save_sign_in(lab.data, SignIn(server=lab.address, token=lab.token))
    settings = lab.settings().model_dump(mode="json")
    code = (
        "import sys; from plank.host.__main__ import run; from plank.host.settings import HostSettings\n"
        f"sys.exit(run(HostSettings(**{settings!r}), {lab.reader!r}))"
    )
    own_group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
    # The lock against two workers is in the temporary folder, and this PC may have a real worker
    places = {name: str(lab.folder) for name in ("TMP", "TEMP", "TMPDIR")}
    return subprocess.Popen([sys.executable, "-c", code], env=os.environ | places, **own_group)


def test_a_killed_worker_is_cleaned_up_after_by_the_next_one(lab):
    lab.plan("hang")
    lab.push()
    program = start_program(lab)
    lab.wait(lambda: (lab.data / "reading/notes.json").exists())
    program.kill()
    program.wait()
    assert lab.inventor_runs() and (lab.workspace / ROBOT).exists()
    lab.push(1, attempt=2)
    lab.run_jobs()
    assert lab.started == ["read hang", "clean-up", "check ok", "read ok"]
    assert len(lab.results) == 1 and lab.inventor_stopped()


def test_ctrl_c_ends_inventor_too_and_a_second_worker_refuses_to_start(lab):
    lab.plan("hang")
    lab.push()
    program = start_program(lab)
    lab.wait(lambda: (lab.data / "reading/notes.json").exists())
    assert start_program(lab).wait(30) == 1
    # Windows can send only Ctrl+Break to another program, which the worker treats the same
    program.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
    assert program.wait(30) == 0
    assert lab.started == ["read hang", "clean-up"] and lab.inventor_stopped()
    assert not (lab.data / "reading/notes.json").exists()
    logs = "".join(p.read_text(encoding="utf-8") for p in Path(lab.data, "logs").glob("*.log"))
    assert "stopped by the user" in logs and "already runs" in logs and lab.token not in logs


def test_a_result_that_is_cut_off_while_the_server_answers_fails_the_job(lab):
    lab.cut_uploads = 99
    lab.push()
    lab.run_jobs(longest_wait_seconds=0.05)
    assert (
        lab.results == [] and "sending the result" in lab.failures[0] and "cut off 3 times" in lab.failures[0]
    )
