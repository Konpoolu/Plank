"""The worker's edit jobs (docs/edits.md), with real child processes, a small server and pretend Inventor."""

import pytest
from worker_lab import ROBOT, Lab, sha

PLATE = "27ABC-300/27ABC-300-001 Arm Plate.ipt"
SET = {"op": "set_parameter", "file": PLATE, "name": "MOUNT_CAMERA_X", "value": "5", "unit": "in"}
NAMED = {"op": "set_property", "file": PLATE, "name": "Description", "value": "Arm plate"}


@pytest.fixture
def lab(tmp_path, fixtures, convention, gear_words):
    lab = Lab(tmp_path, fixtures, convention, gear_words)
    yield lab
    lab.close()


def test_an_edit_sends_only_the_changed_file_and_what_inventor_holds(lab):
    lab.push_edit([SET, NAMED])
    lab.run_edits()
    assert not lab.failures
    (result,) = lab.edit_results
    (edited,) = result["files"]
    assert edited["path"] == PLATE and edited["before"] == sha(lab.robot[PLATE])
    assert lab.uploads[edited["after"]].startswith(lab.robot[PLATE])  # the copy, with the change
    assert edited["size"] == len(lab.uploads[edited["after"]])
    assert result["read_back"] == [{"operation": 0, "value": "5 in"}, {"operation": 1, "value": "Arm plate"}]
    assert "making the edit in Inventor" in lab.steps and lab.started == ["edit ok"]
    assert not (lab.workspace / ROBOT).exists()  # the edited copy goes away with the job


def test_a_rule_that_changes_another_file_fails_the_edit(lab):
    lab.plan("edit-another")
    lab.push_edit([SET])
    lab.run_edits()
    assert "did not change exactly the files" in lab.failures[0]
    assert not lab.uploads and not lab.edit_results


def test_a_changed_library_file_fails_the_edit(lab):
    lab.plan("edit-library")
    lab.push_edit([SET])
    lab.run_edits()
    assert "parts library changed" in lab.failures[0]
    assert not lab.uploads


def test_an_edit_that_changed_nothing_fails(lab):
    lab.plan("edit-nothing")
    lab.push_edit([SET])
    lab.run_edits()
    assert "did not change exactly the files" in lab.failures[0]


def test_inventors_refusal_is_told(lab):
    lab.plan("refuse")
    lab.push_edit([SET])
    lab.run_edits()
    assert lab.failures == ["Inventor could not make the edit: the parameter does not exist"]


def test_a_hanging_edit_is_ended_and_tried_once_more(lab):
    lab.plan("hang", "ok")
    lab.push_edit([SET])
    # Not shorter: with the tests on every core, Python may take seconds to start
    lab.run_edits(time_limit_minutes=0.25)
    assert lab.started == ["edit hang", "clean-up", "edit ok"] and lab.edit_results


def test_a_refused_edit_result_fails_the_attempt(lab):
    lab.result_replies = [(422, "wrong_files")]
    lab.push_edit([SET])
    lab.run_edits()
    assert lab.failures and "did not accept the edit" in lab.failures[0]


# --- An upload that a proxy cuts (K77) ---


def test_an_edited_file_that_is_cut_off_while_the_server_answers_fails_the_job(lab):
    lab.cut_uploads = 99
    lab.push_edit([SET])
    lab.run_edits(longest_wait_seconds=0.05)
    assert lab.edit_results == [] and lab.uploads == {}
    assert "was cut off 3 times" in lab.failures[0] and ".ipt" in lab.failures[0]


def test_an_edited_file_cut_off_once_or_twice_is_sent_again(lab):
    lab.cut_uploads = 2
    lab.push_edit([SET])
    lab.run_edits(longest_wait_seconds=0.05)
    assert lab.failures == [] and len(lab.uploads) == 1 and lab.edit_results
