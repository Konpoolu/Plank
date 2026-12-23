"""Reads assemblies with an Inventor of its own.

It runs in a process of its own with a time limit outside it, because a call to Inventor can hang and cannot
be interrupted. What it writes in its notes lets cleanup.py put the PC in order after it was stopped.
"""

import logging
import time
from pathlib import Path

from plank.host.inventor.calls import explain
from plank.host.inventor.cleanup import Notes, clean_up, write_notes
from plank.host.inventor.editing import apply_and_check, by_file, refuse_ruled
from plank.host.inventor.processes import now, running_inventors
from plank.host.inventor.reader import InventorError, InventorHealth
from plank.host.inventor.reading import outside, read_assembly
from plank.host.inventor.self_test import inertia_sign
from plank.host.inventor.shape_cache import ShapeCache
from plank.host.together import Together
from plank.shared.convention import Convention
from plank.shared.edits import Operation, ReadBack
from plank.shared.extraction import CadReading
from plank.shared.gears import GearWords
from plank.shared.paths import same_file_key

log = logging.getLogger("plank.host.inventor")

ILOGIC = "{3BDD8D79-2179-4B11-8A5A-257B1C0263AC}"
SINGLE_USER = 36353  # kSingleUserMode, the ordinary kind of project file
READ_ONLY_EDITION = 76555  # what Inventor becomes without a licence
PROJECT = "PlankHost"
TIME_TO_QUIT = 20  # seconds


class ComInventorReader:
    """One job: read, then close. Use a new one for the next job, because Inventor's memory only grows.

    `convention` and `gear_words` are not used, as the axes of every part are read. They are accepted because
    the shape of some parts may have to be left out one day.
    """

    def __init__(
        self, convention: Convention, gear_words: GearWords, notes: Path, shape_cache: Path | None = None
    ):
        self._notes_file = notes
        self._notes = Notes()
        self._shapes = ShapeCache(shape_cache)
        self._app = None
        self._rules = None
        self._together = Together()  # with this process, so also when the worker is killed
        self._closed = False
        self._start_problem: str | None = None
        self._project_before: str | None = None
        self._build: str | None = None
        self.broken: dict[str, int] = {}

    def health(self) -> InventorHealth:
        """Starts Inventor if needed, as that is the only way to know that it works. Never raises."""
        try:
            self._start()
            return InventorHealth(
                running=bool(self._app.Ready), signed_in=bool(self._app.LoggedIn), build=self._build
            )
        except Exception as error:
            log.error("Inventor does not work: %s", error)
            return InventorHealth(running=False, signed_in=None, build=self._build)

    def read(self, workspace: Path, top_assembly: str) -> CadReading:
        workspace = workspace.resolve()
        top = workspace / top_assembly
        if not top.is_file():
            raise InventorError(f"The top assembly '{top_assembly}' is not in {workspace}.")
        try:
            self._start()
            sign = inertia_sign(self._app)
            self._use_project(workspace)
            return self._open_and_read(workspace, top, sign)
        except InventorError:
            raise
        except Exception as error:
            raise InventorError(
                f"'{top_assembly}' could not be opened or read: {explain(error)}. Open it in Inventor"
                " yourself to see why, and push again when it opens normally."
            ) from error

    def edit(self, workspace: Path, folder: str, operations: list[Operation]) -> list[ReadBack]:
        """Each file is opened by itself and hidden, with iLogic rules off, and saved with Save2(False):
        only that file, never the files it uses (tested, eighth test). The worker checks what changed."""
        workspace = workspace.resolve()
        try:
            self._start()
            self._use_project(workspace)
            read: list[ReadBack] = []
            for group in by_file(operations, same_file_key).values():
                file = group[0][1].file
                path = workspace / folder / file
                if not path.is_file():
                    raise InventorError(f"'{file}' is not in this version.")
                document = self._app.Documents.Open(str(path), False)  # False: without a window
                try:
                    _refuse_rules(self._rules)
                    self._refuse_files_from_elsewhere(workspace)
                    refuse_ruled(self._rules.Rules(document), group)
                    read += apply_and_check(document, group)
                    document.Save2(False)
                finally:
                    _close(document)
                log.info("edited and saved %s", file)
            return sorted(read, key=lambda item: item.operation)
        except InventorError:
            raise
        except Exception as error:
            raise InventorError(
                f"Inventor could not make the edit: {explain(error)}. Check the proposal's file and names."
            ) from error

    def close(self) -> None:
        self._closed = True
        if self._app is not None:
            self._quit()
        clean_up(self._notes_file)

    def _quit(self) -> None:
        try:
            self._app.Documents.CloseAll()
            if self._project_before:
                _project(self._app, self._project_before).Activate(False)
                _project(self._app, self._notes.project_file).Remove()
            self._app.Quit()
        except Exception as error:
            log.warning("Inventor did not close by itself: %s", error)
        self._app = self._rules = None  # Inventor stays while anything still refers to it
        last = time.monotonic() + TIME_TO_QUIT
        while self._notes.inventor in running_inventors() and time.monotonic() < last:
            time.sleep(1)

    def _start(self) -> None:
        if self._closed:
            raise InventorError("This reader was closed. Make a new one for the next job.")
        if self._start_problem:  # trying again would forget the Inventor that close() still has to end
            raise InventorError(self._start_problem)
        if self._app is not None:
            return
        try:
            self._start_new()
        except Exception as error:
            self._start_problem = str(error)
            raise

    def _start_new(self) -> None:
        self._notes = Notes(running_before=running_inventors(), asked_at=now())
        write_notes(self._notes_file, self._notes)  # before starting: it can hang before it has a number
        app = _new_inventor()
        number = _process_of(app)
        inventor = next((i for i in running_inventors() if i.id == number), None)
        if inventor is None or inventor in self._notes.running_before:
            raise InventorError(
                "Windows gave Plank an Inventor that was already running, perhaps a person's. Nothing was"
                " done with it. Close Inventor on the host PC."
            )
        self._note(inventor=inventor)
        self._together.add(inventor.id)
        app.SilentOperation = True  # no messages, which nobody would see
        version = app.SoftwareVersion
        self._build = f"{version.DisplayVersion} ({version.BuildIdentifier})"
        if version.ProductEdition == READ_ONLY_EDITION:
            raise InventorError("Inventor is in read-only mode. Sign in to Autodesk on the host PC.")
        self._rules = _switch_off_rules(app)
        self._app = app  # last, so that an Inventor that failed a check is never used

    def _note(self, **changes) -> None:
        self._notes = self._notes.model_copy(update=changes)
        write_notes(self._notes_file, self._notes)

    def _use_project(self, workspace: Path) -> None:
        """Inventor finds files through its active project, so it must be one for exactly this folder."""
        if self._project_before:
            raise InventorError("This reader has already read a version. Make a new one for the next job.")
        manager = self._app.DesignProjectManager
        file = workspace / f"{PROJECT}.ipj"
        self._note(project_file=str(file), projects_folder=self._app.FileOptions.ProjectsPath)
        file.unlink(missing_ok=True)  # left by a job that was stopped
        before = manager.ActiveDesignProject.FullFileName
        project = manager.DesignProjects.Add(SINGLE_USER, PROJECT, str(workspace))
        project.UsingUniqueFilenames = True  # find a file by its name when it is not where the CAD says
        project.Activate(False)  # False: only in this Inventor, so a person's own stays as it was
        self._project_before = before

    def _open_and_read(self, workspace: Path, top: Path, sign: int) -> CadReading:
        started = time.monotonic()
        document = self._app.Documents.Open(str(top), False)  # False: without a window
        try:
            opened = time.monotonic()
            _refuse_rules(self._rules)  # again: opening must not have switched them on
            self._refuse_files_from_elsewhere(workspace)
            if document.RequiresUpdate:
                log.warning("%s was saved without its last update; its values are read as saved", top.name)
            reading, self.broken = read_assembly(document._oleobj_, workspace, self._shapes, sign)
            if document.Dirty:
                log.warning("reading changed %s in Inventor's memory; it is not saved", top.name)
        finally:
            _close(document)
        log.info(
            "opened %s in %.1f s and read it in %.1f s", top.name, opened - started, time.monotonic() - opened
        )
        return reading

    def _refuse_files_from_elsewhere(self, workspace: Path) -> None:
        """Also those that only switched-off parts use: they mean that Inventor looked in the wrong place."""
        for document in self._app.Documents:
            file = document.FullFileName
            if file and not Path(file).resolve().is_relative_to(workspace):
                raise InventorError(outside(file, workspace))


def _close(document) -> None:
    """Without saving. A failure here must not hide what went wrong before it."""
    try:
        document.Close(True)
    except Exception as error:
        log.warning("Inventor did not close the assembly: %s", error)


def _new_inventor():
    import pythoncom
    import win32com.client

    for attempt in range(1, 4):
        try:
            return win32com.client.DispatchEx("Inventor.Application")  # always a new one
        except pythoncom.com_error as error:  # seen when another Inventor had just closed
            if attempt == 3:
                raise InventorError(f"Inventor did not start: {error.strerror}") from error
            time.sleep(5)


def _process_of(app) -> int:
    import win32process

    return win32process.GetWindowThreadProcessId(app.MainFrameHWND)[1]


def _switch_off_rules(app):
    """Files can carry small programs (iLogic rules) that run on opening. Pushed files are untrusted.

    Both switches last only as long as this Inventor. Tested with a rule that runs on opening. If iLogic is
    not active yet, Inventor could load it when a file needs it, with rules on. So activate it first.
    """
    import win32com.client

    addin = app.ApplicationAddIns.ItemById(ILOGIC)
    if not addin.Activated:
        addin.Activate()
    rules = win32com.client.dynamic.Dispatch(addin.Automation)
    rules.RulesEnabled = False
    rules.RulesOnEventsEnabled = False
    _refuse_rules(rules)
    return rules


def _refuse_rules(rules) -> None:
    if rules.RulesEnabled or rules.RulesOnEventsEnabled:
        raise InventorError("Inventor's iLogic rules could not be switched off, so nothing was read.")


def _project(app, file: str):
    projects = app.DesignProjectManager.DesignProjects
    return next(project for project in projects if project.FullFileName.casefold() == file.casefold())
