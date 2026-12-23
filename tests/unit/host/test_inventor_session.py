"""Starting and ending Inventor, with pretend processes. No real Inventor is started, listed or ended."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_com import ASSEMBLY, ComError, Several, Thing, document, placed

from plank.host.inventor import calls, cleanup, com, processes
from plank.host.inventor.cleanup import Notes, clean_up, write_notes
from plank.host.inventor.com import ComInventorReader
from plank.host.inventor.processes import InventorProcess, started_by_program
from plank.host.inventor.reader import InventorError

SECOND = 10_000_000
ASKED = 1000 * SECOND
OURS = InventorProcess(id=10, started=str(ASKED + 2 * SECOND), by_program=True)
PERSONS = InventorProcess(id=20, started="100", by_program=False)
OTHER_PROGRAMS = InventorProcess(id=30, started=str(ASKED + 3 * SECOND), by_program=True)


class Pc:
    """The Inventors that run on a pretend PC."""

    def __init__(self):
        self.running = []
        self.ended = []

        self.can_end = True

    def end_with_windows(self, *command):
        number = int(command[-1])
        if self.can_end:
            self.ended.append(number)
            self.running = [i for i in self.running if i.id != number]
        return SimpleNamespace(stderr="Access is denied.")


@pytest.fixture
def pc(monkeypatch):
    pc = Pc()
    monkeypatch.setattr(calls, "_ids", {})
    monkeypatch.setattr(processes, "_run", pc.end_with_windows)
    for module in (processes, cleanup, com):
        monkeypatch.setattr(module, "running_inventors", lambda: list(pc.running))
    monkeypatch.setattr(cleanup, "STILL_COMING", -1)
    monkeypatch.setattr(com, "TIME_TO_QUIT", -1)
    monkeypatch.setattr(processes, "TIME_TO_END", -1)
    monkeypatch.setattr(cleanup, "_target", lambda shortcut: shortcut.read_text(encoding="utf-8"))
    return pc


class Rules:
    """iLogic's two switches. A stuck one does not move."""

    def __init__(self, stuck=None):
        self.switches = {"RulesEnabled": True, "RulesOnEventsEnabled": True}
        self.stuck = stuck

    def __getattr__(self, name):
        return self.__dict__["switches"][name]

    def __setattr__(self, name, value):
        if name in ("switches", "stuck"):
            self.__dict__[name] = value
        elif name != self.stuck:
            self.switches[name] = value


class PretendInventor(Thing):
    """Enough of the application for one job. Opening gives `top`, after checking that rules are off."""

    def __init__(self, pc, folder):
        self.rules = Rules()
        self.top = None
        self.loaded = []
        self.log = []
        self.active = Thing(FullFileName="person.ipj")
        self.active.Activate = lambda for_good: self.log.append(("person's active", for_good))
        self.projects = [self.active]
        self.ilogic = Thing(Activated=True, Automation=self.rules)
        super().__init__(
            Ready=True,
            LoggedIn=True,
            SoftwareVersion=Thing(DisplayVersion="2027", BuildIdentifier=1, ProductEdition=76547),
            ApplicationAddIns=Thing(ItemById=lambda _: self.ilogic),
            FileOptions=Thing(ProjectsPath=str(folder)),
            DesignProjectManager=Thing(ActiveDesignProject=self.active, DesignProjects=Projects(self)),
            Documents=Documents(self),
            Quit=lambda: pc.running.remove(OURS),
        )

    def add(self, _kind, name, folder):
        file = Path(folder) / f"{name}.ipj"
        file.write_text("project", encoding="utf-8")
        project = Thing(FullFileName=str(file))
        project.Activate = lambda for_good: self.log.append(("ours active", for_good))
        project.Remove = lambda: self.log.append("ours off the list")
        self.projects.append(project)
        return project


class Projects:
    def __init__(self, app):
        self.app = app
        self.Add = app.add

    def __iter__(self):
        return iter(self.app.projects)


class Documents:
    def __init__(self, app):
        self.app = app

    def __iter__(self):
        return iter(self.app.loaded)

    def Open(self, file, _visible):  # noqa: N802, the name is Inventor's
        assert not any(self.app.rules.switches.values())
        assert self.app.log == [("ours active", False)]  # False: not for the person using the PC
        return self.app.top

    def CloseAll(self):  # noqa: N802
        pass


@pytest.fixture
def job(pc, tmp_path, monkeypatch, convention, gear_words):
    """A reader whose new Inventor is a pretend one, and a version with one part."""
    workspace = tmp_path / "version"
    part = document(workspace / "27ABC" / "27ABC-100-001 Plate.ipt")
    top = document(
        workspace / "27ABC" / "27ABC-000 Robot.iam", ASSEMBLY, Occurrences=Several(placed("Plate:1", part))
    )
    job = SimpleNamespace(workspace=workspace, top="27ABC/27ABC-000 Robot.iam", notes=tmp_path / "notes.json")
    job.app = PretendInventor(pc, tmp_path)
    job.app.top, job.app.loaded = top, [top, part]
    job.started = 0

    def new_inventor():
        assert Notes.model_validate_json(job.notes.read_bytes()).inventor is None  # noted before it starts
        job.started += 1
        pc.running.append(OURS)
        return job.app

    monkeypatch.setattr(com, "_new_inventor", new_inventor)
    monkeypatch.setattr(com, "_process_of", lambda app: OURS.id)
    monkeypatch.setattr(com, "inertia_sign", lambda app: 1)
    windows = SimpleNamespace(dynamic=SimpleNamespace(Dispatch=lambda thing: thing))
    monkeypatch.setitem(sys.modules, "win32com", SimpleNamespace(client=windows))
    monkeypatch.setitem(sys.modules, "win32com.client", windows)
    job.reader = ComInventorReader(convention, gear_words, job.notes)
    return job


# --- One job ---


def test_a_whole_job_leaves_nothing_behind(pc, job):
    pc.running.append(PERSONS)
    reading = job.reader.read(job.workspace, job.top)
    assert len(reading.documents) == 2
    assert job.reader.health().running
    job.reader.close()
    job.reader.close()
    assert pc.running == [PERSONS]
    assert pc.ended == []  # it closed by itself
    assert job.app.log == [("ours active", False), ("person's active", False), "ours off the list"]
    assert not job.notes.exists()
    assert not (job.workspace / "PlankHost.ipj").exists()


def test_the_notes_always_name_our_inventor_while_it_runs(pc, job):
    assert job.reader.health().running
    assert Notes.model_validate_json(job.notes.read_bytes()).inventor == OURS


def test_health_starts_inventor_once_and_tells_the_build(job):
    assert job.reader.health() == job.reader.health()
    assert job.reader.health().build == "2027 (1)"
    assert job.started == 1


def test_an_inventor_that_does_not_close_is_ended(pc, job):
    job.reader.health()
    job.app.Quit = lambda: None
    job.reader.close()
    assert pc.ended == [OURS.id]


def test_a_file_that_does_not_open_is_explained_to_the_designer(job, monkeypatch):
    def refuse(*_):
        raise ComError()

    monkeypatch.setattr(type(job.app.Documents), "Open", refuse)
    with pytest.raises(InventorError) as told:
        job.reader.read(job.workspace, job.top)
    assert "could not be opened or read: no explanation (error 80004005)." in str(told.value)


@pytest.mark.parametrize("stuck", ["RulesEnabled", "RulesOnEventsEnabled"])
def test_nothing_is_opened_when_rules_stay_on(pc, job, stuck):
    job.app.rules.stuck = stuck
    with pytest.raises(InventorError, match="iLogic rules could not be switched off"):
        job.reader.read(job.workspace, job.top)
    assert job.app.log == []


def test_an_inactive_ilogic_is_loaded_first_so_that_it_cannot_load_later_with_rules_on(job):
    job.app.ilogic = Thing(Activated=False, Automation=None)
    job.app.ilogic.Activate = lambda: setattr(job.app.ilogic, "Automation", job.app.rules)
    assert job.reader.read(job.workspace, job.top)
    assert not any(job.app.rules.switches.values())


def test_rules_that_come_on_while_opening_stop_the_reading(job):
    open_it = job.app.Documents.Open

    def opened(*how):
        document = open_it(*how)
        job.app.rules.RulesEnabled = True
        return document

    job.app.Documents.Open = opened
    with pytest.raises(InventorError, match="iLogic rules could not be switched off"):
        job.reader.read(job.workspace, job.top)


def test_the_read_only_edition_is_refused(pc, job):
    job.app.SoftwareVersion.ProductEdition = 76555
    with pytest.raises(InventorError, match="read-only mode. Sign in"):
        job.reader.read(job.workspace, job.top)


def test_an_inventor_that_failed_to_start_is_not_forgotten(pc, job):
    """The worker asks for the health after every error. That must not start a second one."""
    job.app.SoftwareVersion.ProductEdition = 76555
    with pytest.raises(InventorError):
        job.reader.read(job.workspace, job.top)
    assert not job.reader.health().running
    with pytest.raises(InventorError, match="read-only"):
        job.reader.read(job.workspace, job.top)
    assert job.started == 1
    job.reader.close()
    assert pc.ended == [OURS.id]


def test_an_inventor_that_was_already_running_is_never_used_or_ended(pc, job, monkeypatch):
    pc.running.append(PERSONS)
    monkeypatch.setattr(com, "_new_inventor", lambda: job.app)  # Windows gave the person's one
    monkeypatch.setattr(com, "_process_of", lambda app: PERSONS.id)
    with pytest.raises(InventorError, match="already running, perhaps a person's"):
        job.reader.read(job.workspace, job.top)
    job.reader.close()
    assert pc.running == [PERSONS]
    assert pc.ended == []
    assert not hasattr(job.app, "SilentOperation")  # not even a setting was touched


def test_a_loaded_file_from_elsewhere_stops_the_job_even_if_nothing_active_uses_it(job, tmp_path):
    job.app.loaded.append(document(tmp_path / "elsewhere" / "27ABC-100-009 Old.ipt"))
    with pytest.raises(InventorError, match="outside this version's folder"):
        job.reader.read(job.workspace, job.top)


def test_any_failure_becomes_an_error_for_people(job):
    job.app.top.DocumentType = ComError()
    with pytest.raises(InventorError, match="top assembly could not be read"):
        job.reader.read(job.workspace, job.top)
    with pytest.raises(InventorError, match="is not in"):
        job.reader.read(job.workspace, "27ABC/other.iam")


def test_a_closed_reader_starts_nothing(job):
    job.reader.close()
    assert not job.reader.health().running
    with pytest.raises(InventorError, match="was closed"):
        job.reader.read(job.workspace, job.top)
    assert job.started == 0


# --- Cleaning up from the notes alone ---


def test_clean_up_ends_our_inventor_and_only_its_own_project(pc, tmp_path):
    projects, notes = tmp_path / "projects", tmp_path / "notes.json"
    projects.mkdir()
    ours = tmp_path / "version" / "PlankHost.ipj"
    ours.parent.mkdir()
    ours.write_text("project", encoding="utf-8")
    (projects / "PlankHost.ipj.lnk").write_text(str(ours).upper(), encoding="utf-8")
    (projects / "PlankHost_1.ipj.lnk").write_text(str(tmp_path / "other" / "PlankHost.ipj"), encoding="utf-8")
    (projects / "Person.ipj.lnk").write_text(str(ours), encoding="utf-8")
    pc.running = [PERSONS, OURS]
    write_notes(notes, Notes(inventor=OURS, project_file=str(ours), projects_folder=str(projects)))
    clean_up(notes)
    clean_up(notes)
    assert pc.ended == [OURS.id]
    assert {p.name for p in projects.iterdir()} == {"PlankHost_1.ipj.lnk", "Person.ipj.lnk"}
    assert not ours.exists()
    assert not notes.exists()


def test_a_process_number_that_windows_gave_to_another_inventor_is_left_alone(pc, tmp_path):
    later = OURS.model_copy(update={"started": "900"})
    pc.running = [later]
    write_notes(tmp_path / "notes.json", Notes(inventor=OURS))
    clean_up(tmp_path / "notes.json")
    assert pc.running == [later]


@pytest.mark.parametrize(
    ("new", "ended"),
    [([], []), ([OURS], [OURS.id]), ([OURS, OTHER_PROGRAMS], [])],
    ids=["none", "one", "two"],
)
def test_an_unknown_inventor_is_ended_only_without_doubt(pc, tmp_path, new, ended):
    before = InventorProcess(id=40, started="50", by_program=True)
    opened_by_a_person_since = InventorProcess(id=41, started=str(ASKED + SECOND), by_program=False)
    pc.running = [before, opened_by_a_person_since, *new]
    write_notes(tmp_path / "notes.json", Notes(running_before=[before], asked_at=ASKED))
    clean_up(tmp_path / "notes.json")
    assert pc.ended == ended


@pytest.mark.parametrize("seconds", [-1, 61])
def test_a_new_inventor_from_another_moment_is_not_ours(pc, tmp_path, caplog, seconds):
    other = InventorProcess(id=50, started=str(ASKED + seconds * SECOND), by_program=True)
    pc.running = [other]
    write_notes(tmp_path / "notes.json", Notes(asked_at=ASKED))
    clean_up(tmp_path / "notes.json")
    assert pc.running == [other]
    assert "process 50" in caplog.text  # a person can decide


def test_notes_without_a_start_end_nothing(pc, tmp_path):
    pc.running = [OURS]
    write_notes(tmp_path / "notes.json", Notes())
    clean_up(tmp_path / "notes.json")
    assert pc.running == [OURS]


@pytest.mark.parametrize(
    ("command", "by_program"),
    [
        (r"C:\Program Files\Autodesk\Inventor 2027\Bin\Inventor.exe /Automation -Embedding", True),
        (r'"C:\Program Files\Autodesk\Inventor 2027\Bin\Inventor.exe" -Embedding', True),
        (r'"C:\Program Files\Autodesk\Inventor 2027\Bin\Inventor.exe"', False),
        (r'"C:\Bin\Inventor.exe" "C:\CAD\Automation\27ABC-000 Robot.iam"', False),
        (r'"C:\Bin\Inventor.exe" "C:\CAD\My -Embedding /Automation test\27ABC-000.iam"', False),
        (r"C:\Bin\Inventor.exe C:\CAD\Automation\27ABC-000.iam", False),
        (r'"C:\CAD -Embedding\Inventor.exe"', False),
        ("", False),  # Windows does not show it for another person's programs
    ],
)
def test_only_the_switch_itself_means_started_by_a_program(command, by_program):
    assert started_by_program(command) is by_program


def test_an_inventor_that_cannot_be_ended_stays_in_the_notes(pc, tmp_path):
    pc.running, pc.can_end = [OURS], False
    write_notes(tmp_path / "notes.json", Notes(inventor=OURS))
    with pytest.raises(InventorError, match="could not be ended: Access is denied"):
        clean_up(tmp_path / "notes.json")
    pc.can_end = True
    clean_up(tmp_path / "notes.json")  # the next one finishes the work
    assert pc.ended == [OURS.id]


# --- What Windows answers ---


def windows_answers(monkeypatch, code, output, errors=""):
    monkeypatch.setattr(processes, "os", SimpleNamespace(name="nt"))
    answer = SimpleNamespace(returncode=code, stdout=output, stderr=errors)
    monkeypatch.setattr(processes, "_run", lambda *command: answer)


def test_the_list_of_windows_is_understood(monkeypatch):
    windows_answers(monkeypatch, 0, "[]\n")
    assert processes.running_inventors() == []
    windows_answers(monkeypatch, 0, '[{"started":"5","id":7,"command":"C:\\\\I.exe /Automation -Embedding"}]')
    assert processes.running_inventors() == [InventorProcess(id=7, started="5", by_program=True)]


@pytest.mark.parametrize(
    ("code", "output"), [(1, ""), (1, "[]"), (0, ""), (0, "[{"), (0, "null"), (0, '[{"id": 7}]')]
)
def test_no_clear_answer_never_means_that_none_is_running(monkeypatch, tmp_path, code, output):
    windows_answers(monkeypatch, code, output, "Invalid class")
    write_notes(tmp_path / "notes.json", Notes(inventor=OURS))
    with pytest.raises(InventorError, match="did not say which Inventors are running"):
        clean_up(tmp_path / "notes.json")
    assert Notes.model_validate_json((tmp_path / "notes.json").read_bytes()).inventor == OURS


@pytest.mark.parametrize("text", [None, "", '{"running_before": [', '{"inventor": 5}'])
def test_missing_or_half_written_notes_end_nothing(pc, tmp_path, text):
    pc.running = [OURS]
    if text is not None:
        (tmp_path / "notes.json").write_text(text, encoding="utf-8")
    clean_up(tmp_path / "notes.json")
    assert pc.running == [OURS]
