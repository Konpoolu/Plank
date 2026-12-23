"""Run in a separate program, because logging changes the whole process."""

import subprocess
import sys
from pathlib import Path

from plank.shared import log


def run(folder, code):
    program = f"import sys; from pathlib import Path\nfrom plank.shared.log import start_logging\n{code}"
    result = subprocess.run([sys.executable, "-c", program, str(folder)], capture_output=True, timeout=60)
    logs = sorted(folder.glob("*.log"))
    return result, logs


def test_crash_is_written_to_the_log(tmp_path):
    code = "start_logging('client', Path(sys.argv[1]))\nraise RuntimeError('the file \u00e9 is gone')"
    result, logs = run(tmp_path / "logs", code)
    assert result.returncode == 1
    assert len(logs) == 1
    text = logs[0].read_text(encoding="utf-8")
    assert "the file \u00e9 is gone" in text and "Traceback" in text


def test_crash_in_a_background_thread_is_written_to_the_log(tmp_path):
    code = (
        "import threading\nstart_logging('client', Path(sys.argv[1]))\n"
        "t = threading.Thread(target=lambda: 1 / 0); t.start(); t.join()"
    )
    _, logs = run(tmp_path, code)
    assert "ZeroDivisionError" in logs[0].read_text(encoding="utf-8")


def test_only_the_newest_runs_are_kept(tmp_path):
    for n in range(5):
        (tmp_path / f"host-2020010{n}-000000-1.log").write_text("old")
    (tmp_path / "server-20200101-000000-1.log").write_text("another component")
    _, logs = run(tmp_path, "start_logging('host', Path(sys.argv[1]), keep=3)")
    names = [log.name for log in logs]
    assert sum(name.startswith("host-") for name in names) == 3
    assert "server-20200101-000000-1.log" in names


def test_another_program_may_delete_the_same_old_logs(tmp_path, monkeypatch):
    """Two commands started at the same moment both clean up."""
    for n in range(5):
        (tmp_path / f"client-{n}.log").write_text("old")
    real = Path.stat

    def stat(path, **options):
        if path.name == "client-2.log":
            path.unlink(missing_ok=True)
        return real(path, **options)

    monkeypatch.setattr(Path, "stat", stat)
    log._delete_old_runs(tmp_path, "client", 2)
    assert len(list(tmp_path.iterdir())) == 2
