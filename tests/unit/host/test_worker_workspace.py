import ctypes
import os
from pathlib import Path

import pytest
from worker_lab import LIBRARY, ROBOT, Lab

from plank.host.extract import workspace as module
from plank.host.extract.errors import JobFailed
from plank.host.extract.workspace import Workspace


@pytest.fixture
def lab(tmp_path, fixtures, convention, gear_words):
    lab = Lab(tmp_path, fixtures, convention, gear_words)
    yield lab
    lab.close()


def fill(workspace: Workspace, lab: Lab, files, keep_free=0) -> list[str]:
    """What a job does, without a server. Returns the files that had to be downloaded."""
    needed = workspace.prepare(files, lab.convention, keep_free)
    for item in needed:
        (workspace.downloads / item.file.sha256).write_bytes(lab.contents[item.file.sha256])
        workspace.place(item)
    workspace.note_files(files, lab.convention)
    places = [p.relative_to(workspace.folder).as_posix() for item in needed for p in item.places]
    return sorted(p for p in places if p.startswith(LIBRARY))


@pytest.fixture
def ready(lab):
    """A workspace after its first job, and the files of that job."""
    files = lab.files[lab.push().id]
    workspace = Workspace(lab.data)
    assert len(fill(workspace, lab, files)) == len(lab.library)
    return workspace, files


def test_unchanged_library_files_are_not_read_again(lab, ready, monkeypatch):
    workspace, files = ready
    monkeypatch.setattr(module, "_hash", lambda path: pytest.fail(f"read {path}"))
    assert fill(workspace, lab, files) == []


def test_a_file_with_another_time_is_checked_and_kept_if_it_is_right(lab, ready):
    workspace, files = ready
    os.utime(workspace.folder / LIBRARY / "Spare/Copy.ipt", (1, 1))
    assert fill(workspace, lab, files) == []


def test_changed_and_read_only_library_files_are_replaced(lab, ready):
    workspace, files = ready
    changed = workspace.folder / LIBRARY / "Spare/Copy.ipt"
    changed.write_bytes(b"NOT USED")  # the same size
    os.utime(changed, (1, 1))  # this test is so quick that Windows can give both the same time
    changed.chmod(0o444)
    assert fill(workspace, lab, files) == [f"{LIBRARY}/Spare/Copy.ipt"]
    assert changed.read_bytes() == b"not used"


def test_leftovers_are_removed(lab, ready):
    workspace, files = ready
    left = [f"{LIBRARY}/Old/Motor.ipt", "Another robot/Motor.ipt", "loose.ipt", f"{ROBOT}/x.ipt"]
    for path in left:
        (workspace.folder / path).parent.mkdir(parents=True, exist_ok=True)
        (workspace.folder / path).write_bytes(b"left")
    (workspace.folder / "Plank.ipj").write_bytes(b"the Inventor project")
    fill(workspace, lab, files)
    assert not any((workspace.folder / path).exists() for path in left)
    assert not (workspace.folder / LIBRARY / "Old").exists()
    assert (workspace.folder / "Plank.ipj").exists()


def test_a_library_that_only_another_design_uses_is_set_aside_and_comes_back(lab, ready):
    workspace, files = ready
    alone = files.model_copy(update={"libraries": []})
    fill(workspace, lab, alone)
    assert not (workspace.folder / LIBRARY).exists()
    assert fill(workspace, lab, files) == []


def test_work_that_was_interrupted_is_not_done_twice(lab):
    files = lab.files[lab.push().id]
    workspace = Workspace(lab.data)
    first = next(n for n in workspace.prepare(files, lab.convention, 0) if LIBRARY in str(n.places[0]))
    (workspace.downloads / first.file.sha256).write_bytes(lab.contents[first.file.sha256])
    workspace.place(first)
    again = fill(Workspace(lab.data), lab, files)
    assert len(again) == len(lab.library) - len(first.places)


def test_a_full_disk_is_explained_before_anything_is_downloaded(lab):
    files = lab.files[lab.push().id]
    with pytest.raises(JobFailed, match="Make space"):
        Workspace(lab.data).prepare(files, lab.convention, keep_free=10**18)


def short_name(path: Path) -> str:
    """The second name that Windows gives a long one. Skips the test where there is none."""
    if os.name != "nt":
        pytest.skip("only Windows makes short names")
    found = ctypes.create_unicode_buffer(300)
    ctypes.windll.kernel32.GetShortPathNameW(str(path), found, 300)
    if Path(found.value).name == path.name:
        pytest.skip("this disk makes no short names")
    return Path(found.value).name


def in_folder(files, folder: str):
    design = files.design.model_copy(
        update={"manifest": files.design.manifest.model_copy(update={"folder": folder})}
    )
    return files.model_copy(update={"design": design})


@pytest.mark.parametrize("folder", ["FRCPAR~1", "parts~12", "PARTS~1.V2"])
def test_a_folder_named_like_a_short_name_is_refused(lab, ready, folder):
    workspace, files = ready
    with pytest.raises(JobFailed, match="short name"):
        workspace.prepare(in_folder(files, folder), lab.convention, 0)


def test_two_names_for_one_folder_are_noticed_on_the_disk(lab, ready, monkeypatch):
    workspace, files = ready
    monkeypatch.setattr(module, "_check_folders", lambda manifests: None)  # as if the rule above missed it
    short = short_name(workspace.folder / LIBRARY)
    with pytest.raises(JobFailed, match="for one folder"):
        workspace.prepare(in_folder(files, short), lab.convention, 0)
    assert fill(workspace, lab, files) == []


def test_a_library_file_overwritten_after_its_check_is_never_taken_for_correct(lab, ready):
    workspace, files = ready
    victim = workspace.folder / LIBRARY / "Spare/Copy.ipt"
    for item in workspace.prepare(files, lab.convention, 0):
        (workspace.downloads / item.file.sha256).write_bytes(lab.contents[item.file.sha256])
        workspace.place(item)
    victim.write_bytes(b"NOT USED")  # the same size, by whatever else runs on the PC
    os.utime(victim, (1, 1))
    with pytest.raises(JobFailed, match="was overwritten"):
        workspace.note_files(files, lab.convention)
    assert fill(workspace, lab, files) == [f"{LIBRARY}/Spare/Copy.ipt"]
    assert victim.read_bytes() == b"not used"


def test_a_short_file_name_in_a_library_cannot_replace_another_file(lab, ready):
    workspace, _ = ready
    short = short_name(workspace.folder / LIBRARY / "Electronics/Motors/Example Motor.ipt")
    lab.library[f"Electronics/Motors/{short}"] = b"another part"
    files = lab.files[lab.push(2).id]
    with pytest.raises(JobFailed, match="was overwritten"):
        fill(workspace, lab, files)


@pytest.mark.skipif(os.name != "nt", reason="only Windows limits the length of a path")
def test_a_path_too_long_for_windows_is_explained(lab):
    lab.robot["/".join(["a long folder name"] * 14) + "/x.ipt"] = b"x"
    files = lab.files[lab.push().id]
    with pytest.raises(JobFailed, match="too long for Windows"):
        Workspace(lab.data).prepare(files, lab.convention, 0)
