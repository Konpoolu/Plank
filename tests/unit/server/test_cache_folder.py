"""The cache on disk: readers see whole versions only, whatever happens in between."""

import os
import shutil
import threading

import pytest

from plank.server.cache import CacheFolder, folder
from plank.server.errors import Refused

FILES = {"CAD.md": "new\n", "extraction.json": "{}\n", "parts/27ABC-300 Arm.md": "new\n"}
EARLIER = {"CAD.md": "old\n", "extraction.json": "{}\n", "parts/Gone.md": "old\n"}


@pytest.fixture
def cache(tmp_path):
    return CacheFolder(tmp_path / "cache")


def test_a_published_version_can_be_read(cache):
    assert not cache.has("demo", "v0001")
    assert cache.read("demo", "v0001", "CAD.md") is None
    files = {**FILES, "parts/Träger.md": "line\r\nend · ²\n"}
    cache.publish("demo", "v0001", files)
    assert cache.has("demo", "v0001")
    assert {path: cache.read("demo", "v0001", path) for path in files} == files


def test_publishing_again_replaces_every_file(cache):
    cache.publish("demo", "v0001", EARLIER)
    cache.publish("demo", "v0001", FILES)
    assert cache.read("demo", "v0001", "CAD.md") == "new\n"
    assert cache.read("demo", "v0001", "parts/Gone.md") is None
    assert sorted(path.name for path in (cache.root / "demo").iterdir()) == ["v0001"]


def test_a_version_that_would_fill_the_disk_is_refused(tmp_path, monkeypatch):
    cache = CacheFolder(tmp_path / "cache", keep_free=1000)
    cache.publish("demo", "v0001", EARLIER)
    size = sum(len(text.encode()) for text in FILES.values())
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(folder.shutil, "disk_usage", lambda _: usage._replace(free=1000 + size - 1))
    with pytest.raises(Refused, match="disk is full"):
        cache.publish("demo", "v0001", FILES)
    assert everything(cache, "v0001") == EARLIER
    monkeypatch.setattr(folder.shutil, "disk_usage", lambda _: usage._replace(free=1000 + size))
    cache.publish("demo", "v0001", FILES)
    assert everything(cache, "v0001") == FILES


def test_everything_is_still_there_after_a_restart(cache):
    cache.publish("demo", "v0001", FILES)
    again = CacheFolder(cache.root)
    assert again.read("demo", "v0001", "CAD.md") == "new\n"


# --- Strangers ----------------------------------------------------------------------------------------

HOSTILE_PATHS = [
    *("", ".", "..", "/", "\\", "parts", "parts/", "nothing.md", "CAD.md/", "./CAD.md", "parts/../CAD.md"),
    *("../v0002/CAD.md", "../current", "..\\current", "../../../secret.txt", "/etc/passwd", "C:/secret.txt"),
    *("C:secret.txt", "//server/share/a", "CAD.md\x00", "CAD.md::$DATA", "CAD.md ", "CAD.md.", "con", "NUL"),
    *("parts//27ABC-300 Arm.md", "PARTS/27ABC-300 Arm.md", "cad.md", "CAD.md\n", "~/x", "%2e%2e/current"),
    *("a" * 5000, "\ud800"),
]


@pytest.mark.parametrize("path", HOSTILE_PATHS, ids=range(len(HOSTILE_PATHS)))
def test_hostile_paths_give_nothing(cache, path):
    cache.publish("demo", "v0001", FILES)
    cache.publish("demo", "v0002", FILES)
    (cache.root.parent / "secret.txt").write_text("secret", encoding="utf-8")
    assert cache.read("demo", "v0001", path) is None


@pytest.mark.parametrize("name", ["..", ".", "", "demo/v0001", "../cache/demo", "v0001\n", ".new", "v1"])
def test_hostile_versions_give_nothing(cache, name):
    cache.publish("demo", "v0001", FILES)
    assert cache.read("demo", name, "CAD.md") is None
    assert not cache.has("demo", name)
    with pytest.raises(ValueError):
        cache.publish("demo", name, FILES)


@pytest.mark.parametrize("name", ["..", ".", "", "demo/v0001", "../cache/demo", "demo\n", ".new"])
def test_hostile_projects_give_nothing(cache, name):
    cache.publish("demo", "v0001", FILES)
    assert cache.read(name, "v0001", "CAD.md") is None
    assert not cache.has(name, "v0001")
    with pytest.raises(ValueError):
        cache.publish(name, "v0001", FILES)


@pytest.mark.parametrize(
    "files", [{}, {"../out.md": "x"}, {"/out.md": "x"}, {"A.md": "x", "a.md": "y"}, {"con": "x"}]
)
def test_bad_files_are_refused_before_anything_is_written(cache, files):
    with pytest.raises(ValueError):
        cache.publish("demo", "v0001", files)
    assert list(cache.root.iterdir()) == []


def link(place, target):
    """A link to a folder. Windows lets everyone make a junction, but not a symbolic link."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(place))
    else:
        place.symlink_to(target, target_is_directory=True)


def test_links_out_of_a_version_are_not_followed(cache):
    cache.publish("demo", "v0001", FILES)
    outside = cache.root.parent / "outside"
    outside.mkdir()
    (outside / "CAD.md").write_text("secret", encoding="utf-8")
    link(cache.root / "demo" / "v0001" / "more", outside)
    link(cache.root / "demo" / "v0002", outside)
    assert cache.read("demo", "v0001", "more/CAD.md") is None
    assert cache.read("demo", "v0002", "CAD.md") is None
    assert not cache.has("demo", "v0002")


# --- Power cuts ---------------------------------------------------------------------------------------


class PowerCut(BaseException):
    """Not an Exception, so that no clean-up for ordinary errors runs: after a power cut none does."""


def cut_the_power(monkeypatch, after: int) -> None:
    """Let `after` writes, renames, syncs and deletions happen, and stop in the middle of the next."""
    left = [after]

    def stopping(real, half_done=lambda *_: None):
        def step(*args, **kwargs):
            if left[0] == 0:
                half_done(*args, **kwargs)
                raise PowerCut
            left[0] -= 1
            return real(*args, **kwargs)

        return step

    def half_written(file, text):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text[:1], encoding="utf-8")

    def half_deleted(place, **_):
        for file in [file for file in sorted(place.rglob("*")) if file.is_file()][:1]:
            file.unlink()

    monkeypatch.setattr(folder, "_write", stopping(folder._write, half_written))
    monkeypatch.setattr(folder, "_rename", stopping(folder._rename))
    monkeypatch.setattr(folder, "_save_to_disk", stopping(folder._save_to_disk))
    monkeypatch.setattr(folder.shutil, "rmtree", stopping(shutil.rmtree, half_deleted))


def everything(cache, version) -> dict[str, str] | None:
    if not cache.has("demo", version):
        return None
    place = cache.root / "demo" / version
    names = [file.relative_to(place).as_posix() for file in place.rglob("*") if file.is_file()]
    return {name: cache.read("demo", version, name) for name in names}


@pytest.mark.parametrize("version", ["v0001", "v0002"])  # replacing a version, and adding one
def test_a_power_cut_at_any_step_leaves_a_whole_version(tmp_path, version):
    before = EARLIER if version == "v0001" else None
    finished, steps = False, 0
    while not finished:
        cache = CacheFolder(tmp_path / str(steps))
        cache.publish("demo", "v0001", EARLIER)
        with pytest.MonkeyPatch.context() as monkeypatch:
            cut_the_power(monkeypatch, after=steps)
            try:
                cache.publish("demo", version, FILES)
                finished = True
            except PowerCut:
                pass

        again = CacheFolder(cache.root)  # the server starts again
        found = everything(again, version)
        assert found == FILES or (found == before and not finished), f"after {steps} steps"
        left = {path.name for path in (cache.root / "demo").iterdir()}
        assert left == {"v0001"} | ({version} if found else set()), f"after {steps} steps"

        again.publish("demo", version, FILES)  # the job runs again
        assert everything(again, version) == FILES
        steps += 1
    assert steps > 6  # the power was really cut at many places


def test_if_windows_keeps_refusing_the_earlier_try_stays(cache, monkeypatch):
    cache.publish("demo", "v0001", EARLIER)
    real = os.replace

    def refuse(source, target):
        if source.name == ".new":
            raise PermissionError("a virus scanner has the file open")
        real(source, target)

    monkeypatch.setattr(folder.time, "sleep", lambda _: None)
    monkeypatch.setattr(folder.os, "replace", refuse)
    with pytest.raises(PermissionError):
        cache.publish("demo", "v0001", FILES)
    assert everything(cache, "v0001") == EARLIER


def test_readers_never_see_a_version_disappear_while_it_is_replaced(cache):
    cache.publish("demo", "v0001", FILES)
    seen, stop = set(), threading.Event()

    def keep_reading():
        while not stop.is_set():
            page = cache.read("demo", "v0001", "CAD.md")
            seen.add((cache.has("demo", "v0001"), page))

    readers = [threading.Thread(target=keep_reading) for _ in range(3)]
    for reader in readers:
        reader.start()
    try:
        for n in range(20):
            cache.publish("demo", "v0001", EARLIER if n % 2 else FILES)
    finally:
        stop.set()
        for reader in readers:
            reader.join()
    assert seen <= {(True, "new\n"), (True, "old\n")}


# --- Files kept in memory -----------------------------------------------------------------------------


def test_an_unchanged_file_is_read_once(cache):
    cache.publish("demo", "v0001", FILES)
    first = cache.read("demo", "v0001", "CAD.md")
    assert cache.read("demo", "v0001", "CAD.md") is first


def test_a_file_that_changed_or_disappeared_on_the_disk_is_noticed(cache):
    cache.publish("demo", "v0001", FILES)
    cache.read("demo", "v0001", "CAD.md")
    file = cache.root / "demo" / "v0001" / "CAD.md"
    file.write_bytes(b"other\n")
    assert cache.read("demo", "v0001", "CAD.md") == "other\n"
    file.unlink()
    assert cache.read("demo", "v0001", "CAD.md") is None


def test_only_the_last_files_are_kept(cache, monkeypatch):
    monkeypatch.setattr(folder, "MOST_REMEMBERED", 10)
    many = {f"parts/{number}.md": "12345" for number in range(6)}
    cache.publish("demo", "v0001", many)
    assert everything(cache, "v0001") == many
    assert cache._remembered == sum(len(text) for *_, text in cache._texts.values()) == 10
