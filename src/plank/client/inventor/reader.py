"""Runs in a process of its own: opens one assembly in Inventor and writes down which files it uses.

The API facts behind this are in docs/inventor-test-results.md. Started by plank.client.inventor.
"""

import json
import sys
import time
from pathlib import Path

ASSEMBLY = 12291  # kAssemblyDocumentObject
ILOGIC = "{3BDD8D79-2179-4B11-8A5A-257B1C0263AC}"
SINGLE_USER = 36353  # kSingleUserMode, the ordinary kind of project file


def read(workspace: str, top: str, answer: str, notes: str) -> None:
    started = time.monotonic()
    app = _open_inventor()
    before = None
    try:
        ours = {"inventor": _process_of(app)}
        _write(
            notes, ours
        )  # fails if the designer has stopped the check: the folder is gone, so close Inventor
        projects = app.DesignProjectManager
        before = projects.ActiveDesignProject.FullFileName
        rules = _switch_off_rules(app)
        _write(notes, ours | {"project_before": before})
        project, made = _choose_project(projects, Path(workspace))
        document = app.Documents.Open(top, False)  # False: without a window
        if rules and (rules.RulesEnabled or rules.RulesOnEventsEnabled):
            raise RuntimeError("Inventor switched its iLogic rules on again")
        result = _look(document)
        document.Close(True)  # True: without saving
        result |= {"project_file": project, "project_made": made, "seconds": time.monotonic() - started}
    finally:
        try:
            app.Documents.CloseAll()
            _activate(app.DesignProjectManager, before)
        finally:
            app.Quit()
    _write(answer, result)


def project(workspace: str, answer: str, notes: str) -> None:
    """Make an Inventor project for a workspace that has none. The designer's active one stays active."""
    app = _open_inventor()
    before = None
    try:
        ours = {"inventor": _process_of(app)}
        _write(notes, ours)  # as in `read`
        projects = app.DesignProjectManager
        before = projects.ActiveDesignProject.FullFileName
        _write(notes, ours | {"project_before": before})
        file, _ = _choose_project(projects, Path(workspace))
    finally:
        try:
            _activate(app.DesignProjectManager, before)
        finally:
            app.Quit()
    _write(answer, {"project_file": file})


def loaded(answer: str) -> None:
    """Which files the designer's own Inventor has in memory, including those inside an open assembly."""
    import win32com.client

    app = win32com.client.GetActiveObject("Inventor.Application")
    documents = app.Documents._oleobj_
    files, unsaved = [], []
    for number in range(1, _ask(documents, "Count") + 1):
        document = _ask(documents, "Item", number)
        file = _ask(document, "FullFileName")
        if file:  # one that was never saved has no name
            files.append(file)
            if _ask(document, "Dirty"):
                unsaved.append(file)
    _write(answer, {"files": files, "unsaved": unsaved})


def restore(project: str) -> None:
    """Make this Inventor project the active one again, after a reader had to be stopped."""
    app = _open_inventor()
    try:
        _activate(app.DesignProjectManager, project)
    finally:
        app.Quit()


def _open_inventor():
    import pythoncom
    import win32com.client

    for attempt in range(1, 4):
        try:
            app = win32com.client.DispatchEx("Inventor.Application")  # a new one, never the designer's
            break
        except pythoncom.com_error:  # seen when another Inventor had just closed; a moment later it works
            if attempt == 3:
                raise
            time.sleep(5)
    app.SilentOperation = True  # no messages, which nobody would see
    return app


def _switch_off_rules(app):
    """Files can carry small programs (iLogic rules), and the check is only meant to look. Lasts as long as
    this Inventor, so the designer's own is not changed. The worker does the same (host/inventor/com.py)."""
    import pythoncom
    import win32com.client

    try:
        addin = app.ApplicationAddIns.ItemById(ILOGIC)
    except pythoncom.com_error:
        return None  # this Inventor has no iLogic, so no rule can run
    if not addin.Activated:
        addin.Activate()  # otherwise Inventor could load it with a file, with rules on
    rules = win32com.client.dynamic.Dispatch(addin.Automation)
    rules.RulesEnabled = rules.RulesOnEventsEnabled = False
    return rules


def _process_of(app) -> int:
    import win32process

    return win32process.GetWindowThreadProcessId(app.MainFrameHWND)[1]


def _choose_project(projects, workspace: Path) -> tuple[str, bool]:
    """Inventor finds files through its project file (.ipj), so the one in the workspace must be active.

    A new PC has none, and then Inventor would not find the libraries. Returns the file and whether it is new.
    """
    found = sorted(workspace.glob("*.ipj"))
    if not found:
        made = projects.DesignProjects.Add(SINGLE_USER, "Plank", str(workspace))
        made.UsingUniqueFilenames = True  # find a file by its name when it is not where the CAD says
        made.Save()
        made.Activate()
        return made.FullFileName, True
    if len(found) == 1:
        _activate(projects, str(found[0]))
    return projects.ActiveDesignProject.FullFileName, False  # of several, the designer's choice


def _activate(projects, file: str | None) -> None:
    if not file or projects.ActiveDesignProject.FullFileName.casefold() == file.casefold():
        return
    known = [
        project for project in projects.DesignProjects if project.FullFileName.casefold() == file.casefold()
    ]
    (known[0] if known else projects.DesignProjects.AddExisting(file)).Activate()


def _ask(thing, name: str, *arguments):
    """Read a property of an Inventor object, or call it, without pywin32's usual wrapper.

    The wrapper first asks Inventor to describe every new object, and a robot has thousands. Asking directly
    gives the same answers in about a third of the time (docs/file-manager-results.md). `thing` is what the
    wrapper holds inside as `_oleobj_`, and so is every object this returns.
    """
    import pythoncom

    how = pythoncom.DISPATCH_PROPERTYGET | pythoncom.DISPATCH_METHOD
    return thing.Invoke(thing.GetIDsOfNames(name), 0, how, True, *arguments)


def _look(document) -> dict:
    used = {_file(document.FullDocumentName)}
    missing: dict[str, dict] = {}
    unreadable: list[str] = []
    parts = {}
    for place, occurrence in _walk(document.ComponentDefinition.Occurrences._oleobj_, document.DisplayName):
        try:
            reference = _ask(occurrence, "ReferencedDocumentDescriptor")
            if reference is None:  # a virtual component, which has no file
                continue
            path = _file(_ask(reference, "FullDocumentName"))
            if _ask(reference, "ReferenceMissing"):
                first = {"path": path, "used_in": place, "placements": 0}
                missing.setdefault(path.casefold(), first)["placements"] += 1
                continue
            if path not in used:
                used.add(path)
                parts[path] = _ask(reference, "ReferencedDocument")
        except Exception as error:
            unreadable.append(f"{place}: {error}")
    return {
        "used": sorted(used),
        "missing": sorted(missing.values(), key=lambda item: item["path"]),
        "missing_sources": sorted(_missing_sources(parts)),
        "unreadable": unreadable,
    }


def _walk(occurrences, place: str):
    """Every active part and subassembly, with where it is. Suppressed ones are switched off, so skip them."""
    for number in range(1, _ask(occurrences, "Count") + 1):
        occurrence = _ask(occurrences, "Item", number)
        if _ask(occurrence, "Suppressed"):
            continue
        here = f"{place} > {_ask(occurrence, 'Name')}"
        yield here, occurrence
        try:
            assembly = _ask(occurrence, "DefinitionDocumentType") == ASSEMBLY
            inside = _ask(occurrence, "SubOccurrences") if assembly else None
        except Exception:  # a missing subassembly has nothing inside
            inside = None
        if inside is not None:
            yield from _walk(inside, here)


def _missing_sources(parts: dict) -> set[str]:
    found = set()
    for path, document in parts.items():
        if document is None or _ask(document, "DocumentType") == ASSEMBLY:
            continue  # what an assembly needs was found by walking through it
        references = _ask(document, "ReferencedDocumentDescriptors")
        for number in range(1, _ask(references, "Count") + 1):
            reference = _ask(references, "Item", number)
            if _ask(reference, "ReferenceMissing"):
                found.add(f"{Path(path).name}: {_file(_ask(reference, 'FullDocumentName'))}")
    return found


def _file(full_name: str) -> str:
    """Inventor writes a model state after the path: C:\\CAD\\Gear.ipt<14T>. Windows forbids < in a name."""
    return full_name.split("<", 1)[0]


def _write(file: str, data: dict) -> None:
    temporary = Path(file + ".new")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(file)


if __name__ == "__main__":
    {"read": read, "project": project, "loaded": loaded, "restore": restore}[sys.argv[1]](*sys.argv[2:])
