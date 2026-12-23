"""The real worker, except that its Inventor is as slow as the test wants.

Started like `python -m plank.host`, with one argument in front: a file. While that file exists, every reading
waits. So a test can stop the worker or the server in the middle of a job, and not only when it is lucky.
"""

import sys
import time
from pathlib import Path

from plank.host import __main__ as worker
from plank.host.extract import child
from plank.host.inventor.fake import FakeInventorReader

HOLD = Path(sys.argv[1])
READER = "reader"  # in front of the arguments when the worker starts this file as its reader


class HeldReader(FakeInventorReader):
    def read(self, workspace, top_assembly):
        while HOLD.exists():
            time.sleep(0.05)
        return super().read(workspace, top_assembly)


if __name__ == "__main__":
    if sys.argv[2] == READER:
        child.FakeInventorReader = HeldReader
        sys.exit(child.main(sys.argv[3:]))
    worker.READER = (sys.executable, __file__, str(HOLD), READER)
    sys.exit(worker.main(sys.argv[2:]))
