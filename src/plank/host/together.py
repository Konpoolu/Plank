"""Windows ends a program together with this one, however this one ends.

Without it, a worker that is killed leaves its Inventor or its model running, with the memory and a licence.
"""

import logging
import os

log = logging.getLogger("plank.host.together")


class Together:
    """Keep this object as long as the programs may run: when it goes, Windows ends them."""

    def __init__(self):
        self._job = None

    def add(self, process: int) -> None:
        """Only this program, not the helpers it starts: a person's own Inventor may share Autodesk's.

        A failure is only logged, because the next worker still cleans up as before.
        """
        if os.name != "nt":
            return
        try:
            self._add(process)
        except Exception as error:
            log.warning("process %s would outlive this one if it is killed: %s", process, error)

    def _add(self, process: int) -> None:
        import win32api
        import win32con
        import win32job

        if self._job is None:
            job = win32job.CreateJobObject(None, "")
            limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
            limits["BasicLimitInformation"]["LimitFlags"] = (
                win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | win32job.JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK
            )
            win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
            self._job = job
        handle = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, process)
        win32job.AssignProcessToJobObject(self._job, handle)
