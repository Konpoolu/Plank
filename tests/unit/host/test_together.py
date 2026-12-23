"""Windows ends what the worker started when the worker itself is killed. Real processes, no Inventor."""

import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

# A venv's python.exe only starts the real one as a child, and only the process itself is added
PYTHON = getattr(sys, "_base_executable", sys.executable)

WORKER = """
import subprocess, sys, time
from plank.host.together import Together
child = subprocess.Popen([sys.argv[1], "-c", "import time; time.sleep(60)"])
together = Together()
together.add(child.pid)
print(child.pid, flush=True)
time.sleep(60)
"""


def test_a_killed_worker_takes_its_program_with_it():
    import win32api
    import win32con
    import win32event

    worker = subprocess.Popen([sys.executable, "-c", WORKER, PYTHON], stdout=subprocess.PIPE, text=True)
    try:
        child = win32api.OpenProcess(win32con.SYNCHRONIZE, False, int(worker.stdout.readline()))
        assert win32event.WaitForSingleObject(child, 300) == win32event.WAIT_TIMEOUT  # it runs
        worker.kill()
        assert win32event.WaitForSingleObject(child, 10_000) == win32event.WAIT_OBJECT_0
    finally:
        worker.kill()
        worker.communicate()
