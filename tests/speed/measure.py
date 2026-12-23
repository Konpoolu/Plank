"""How long Plank's own work takes, and a hash of every result, to compare two versions of the code.

    python tests/speed/measure.py out.json --design FOLDER [FOLDER ...]     # extraction.json of real robots
    python tests/speed/measure.py --compare before.json after.json

To measure another copy of the code, set PYTHONPATH to its `src`. Without --design it uses the invented robot.
The output holds times and hashes only, never values from the CAD.
"""

# ruff: noqa: B023  (every function made in a loop is run before the loop goes on)

import argparse
import hashlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parents[2]
VERSIONS = 4  # released versions of each design
FILES = 4000  # in the invented parts library that `plank status` looks through


def fingerprint(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


class Times:
    def __init__(self):
        self.results = {}

    def measure(self, name, work, runs=5, prepare=lambda: None, shown=lambda value: value):
        """The median of some runs, and the hash of what they gave. `first` is the first run alone."""
        times, hashes = [], set()
        for _ in range(runs):
            prepare()
            start = time.perf_counter()
            value = work()
            times.append(time.perf_counter() - start)
            hashes.add(fingerprint(shown(value)))
        self.results[name] = {
            "median_ms": statistics.median(times) * 1000,
            "first_ms": times[0] * 1000,
            "result": sorted(hashes),
        }
        print(f"{name:52} {statistics.median(times) * 1000:10.2f} ms   first {times[0] * 1000:10.2f}")


def changed(robot: dict, number: int) -> dict:
    """A later version: some parts heavier, one library part moved."""
    robot = json.loads(json.dumps(robot))
    for document in robot["documents"][:: 7 + number]:
        if isinstance(document["mass"]["mass_kg"], float):
            document["mass"]["mass_kg"] = round(document["mass"]["mass_kg"] * (1 + number / 50), 6)
    place = robot["occurrences"][-1]["transform"]
    if "translation_mm" in place:
        place["translation_mm"][0] += 5.0 * number
    return robot


class Lab:
    """A server's data folder with released and readable versions, made without any HTTP."""

    def __init__(self, folder: Path, designs: list[Path]):
        from plank.server import cache
        from plank.server.api import accounts
        from plank.server.api.accounts import Role
        from plank.server.api.app import create_app
        from plank.server.cache.render import Release, render
        from plank.server.files import versions
        from plank.server.settings import ServerSettings
        from plank.shared.api import NewProject, NewVersion, ProjectKind
        from plank.shared.extraction import Extraction
        from plank.shared.manifest import Manifest

        settings = ServerSettings(
            data_folder=folder,
            convention_file=ROOT / "config" / "convention.yaml",
            gear_words_file=ROOT / "config" / "gears.yaml",
            keep_free_mb=0,
        )
        self.app = create_app(settings)
        state = self.app.state
        self.db, self.cache, self.convention = state.db, state.cache, state.convention
        self.words, self.documents = state.gear_words, state.documents
        self.app.state.store.has = lambda sha256, size: True  # the CAD files themselves are not needed
        key = folder / "redaction.key"
        key.write_bytes(bytes(range(32)))  # fixed, so that placeholders can be compared
        with self.db.write() as con:
            person = accounts.create_person(con, "Dev", {Role.DESIGNER}, "test")
        caller = accounts.Caller(person, "Dev", frozenset())
        self.designs, self.extractions, self.releases = [], {}, {}
        for source in designs:
            robot = json.loads(source.read_text(encoding="utf-8"))
            read = Extraction.model_validate(robot)
            top = next(d for d in read.documents if d.key == read.top_assembly).path
            home = top.split("/")[0]
            own = {d["path"]: d["sha256"] for d in robot["documents"] if d["path"].startswith(f"{home}/")}
            name = robot["project"]
            self.designs.append(name)
            with self.db.write() as con:
                versions.create_project(
                    con, NewProject(id=name, folder=home, kind=ProjectKind.DESIGN), caller
                )
            for number in range(1, VERSIONS + 1):
                version, known = f"v{number:04d}", changed(robot, number) if number > 1 else robot
                files = [
                    {"path": p.partition("/")[2], "size": 1000 + number, "sha256": s} for p, s in own.items()
                ]
                manifest = Manifest(
                    project=name,
 folder=home,
 files=files,
 base_version=f"v{number - 1:04d}" if number > 1 else None,
                    top_assembly=top.partition("/")[2],
                )  # fmt: skip
                new = NewVersion(manifest=manifest, message="test")
                versions.release(self.db, state.store, self.convention.files, name, new, caller)
                known = known | {"version": version, "manifest_sha256": manifest.sha256()}
                extraction = Extraction.model_validate_json(json.dumps(known))
                release = Release(pushed_by="Dev", libraries=[])
                files = render(extraction, release, self.convention) | {cache.MANIFEST: manifest.sha256()}
                self.cache.publish(name, version, files)
                self.extractions[name, version], self.releases[name, version] = extraction, release

    def fresh_book(self):
        """The list of secrets of a server that has just started."""
        from plank.server.redaction.book import Book

        state = self.app.state
        key = state.settings.data_folder / "redaction.key"
        return Book(self.db, self.cache, self.documents, self.convention, key, state.redaction_book.checks,
                    state.settings.readable_numbers)  # fmt: skip

    def tools(self):
        from plank.server.context import ContextTools

        return ContextTools(self.db, self.cache, self.documents)


def measure_server(times: Times, folder: Path, designs: list[Path]) -> None:
    from plank.server.api.bodies import read_json
    from plank.server.cache.render import render
    from plank.server.context import mcp
    from plank.server.jobs.status import all_designs, cache_status
    from plank.server.redaction.messages import redact_request
    from plank.shared.convention import check_convention
    from plank.shared.extraction import Extraction
    from plank.shared.gears import work_out_drives
    from plank.shared.schema import canonical_json

    start = time.perf_counter()
    lab = Lab(folder, designs)
    print(f"(set up in {time.perf_counter() - start:.1f} s)")
    newest, oldest = f"v{VERSIONS:04d}", "v0001"

    for name in lab.designs:
        extraction, release = lab.extractions[name, newest], lab.releases[name, newest]
        text = canonical_json(extraction)
        # --- When the Windows host has read a version
        times.measure(f"{name}: gears", lambda: work_out_drives(extraction, lab.convention, lab.words), 3,
                      shown=lambda drives: drives.model_dump_json())  # fmt: skip
        times.measure(f"{name}: naming rules", lambda: check_convention(extraction, lab.convention), 3,
                      shown=lambda found: [v.model_dump() for v in found])  # fmt: skip
        times.measure(f"{name}: write extraction.json", lambda: canonical_json(extraction), 3)
        times.measure(
            f"{name}: check the JSON", lambda: read_json(text.encode(), 2_500_000), 3, shown=lambda v: 0
        )
        times.measure(f"{name}: read extraction.json", lambda: Extraction.model_validate_json(text), 3,
                      shown=lambda read: read == extraction)  # fmt: skip
        times.measure(
            f"{name}: render CAD.md and all files", lambda: render(extraction, release, lab.convention), 3
        )

    # --- What the pages show
    times.measure("status of all designs", lambda: all_designs(lab.db, lab.cache), 10,
                  shown=lambda found: [s.model_dump() for s in found])  # fmt: skip
    for name in lab.designs:
        times.measure(f"{name}: status", lambda: cache_status(lab.db, lab.cache, name), 10,
                      shown=lambda found: found.model_dump())  # fmt: skip
        times.measure(f"{name}: changes page", lambda: lab.tools().change_lines(name, newest), 5, shown=repr)
        times.measure(
            f"{name}: violations page", lambda: lab.tools().violation_rows(name, newest), 5, shown=repr
        )
        times.measure(f"{name}: facts for the Ask page", lambda: lab.tools().facts(name), 5, shown=repr)

    # --- Redaction: a server that just started, and then
    books = []
    times.measure(
        "list of secrets after a start",
        lambda: books.append(lab.fresh_book()) or books[-1].table(),
        3,
        shown=lambda table: sorted(table.value_of.items()),
    )
    book = books[-1]
    times.measure("list of secrets again", book.table, 10, shown=lambda table: len(table.value_of))

    # --- What Claude Code asks
    questions = [("list_projects", {})]
    for name in lab.designs:
        part = next(iter(sorted(p for p in render(lab.extractions[name, newest], lab.releases[name, newest],
                                                  lab.convention) if p.startswith("parts/"))))  # fmt: skip
        questions += [
            ("get_cad_index", {"project": name}),
            ("get_cad_index", {"project": name, "section": "Motors"}),
            ("get_part", {"project": name, "name": part.removeprefix("parts/").removesuffix(".md")}),
            ("get_part", {"project": name, "name": "bearing"}),
            ("find_parameter", {"project": name, "query": "motor gear ratio"}),
            ("find_parameter", {"project": name, "query": "bumper mass"}),
            ("find_parameter", {"project": name, "query": "plate", "version": oldest}),
            ("find_parameter", {"project": name, "query": "flywheel zebra"}),
            ("get_violations", {"project": name}),
            ("diff_versions", {"project": name}),
            ("diff_versions", {"project": name, "old": oldest}),
        ]
    results = []
    for kind, table in (("plain", None), ("redacted", book.table)):
        for tool, arguments in questions:
            message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": arguments}}  # fmt: skip

            def ask(message=message, table=table):
                return mcp.answer(message, lab.tools(), table)

            what = " ".join(arguments.values())
            times.measure(
                f"{kind} {tool} {fingerprint(what)[:4]} {'' if len(what) > 40 else what}".strip(), ask, 3
            )
            if table is None:
                results.append(ask()["result"]["content"][0]["text"])

    # --- The gateway: a conversation that grows by one turn at a time
    code = (ROOT / "examples" / "sim-java" / "PlankSim.java").read_text(encoding="utf-8")
    docs = [(ROOT / "docs" / name).read_text(encoding="utf-8") for name in ("PLAN.md", "redaction.md")]
    turns = [{"role": "user", "content": f"Look at this file:\n{code}"}]
    for number, text in enumerate([*results, *docs]):
        turns += [
            {"role": "assistant", "content": [{"type": "tool_use", "id": f"t{number}", "name": "Read",
                                               "input": {"path": f"src/File{number}.java"}}]},
            {
"role": "user",
 "content": [{"type": "tool_result", "tool_use_id": f"t{number}", "content": text}],
},
        ]  # fmt: skip
    size = sum(len(json.dumps(turn)) for turn in turns)
    print(f"(a conversation of {size / 1000:.0f} KB)")
    body = {"model": "m", "system": docs[0][:5000], "messages": turns}
    tables = []

    def new_table():
        book = lab.fresh_book()
        tables.append(book.table())

    times.measure("gateway: a whole new conversation", lambda: redact_request(body, tables[-1]), 3, new_table)
    longer = {**body, "messages": [*turns, {"role": "user", "content": f"{results[1]}\nAnd now?"}]}
    times.measure("gateway: the next turn", lambda: redact_request(longer, tables[-1]), 5,
                  lambda: (new_table(), redact_request(body, tables[-1])))  # fmt: skip


def measure_client(times: Times, folder: Path) -> None:
    from plank.client.workspace import ProjectNotes, Workspace
    from plank.shared.api import ProjectKind
    from plank.shared.convention import load_convention
    from plank.shared.manifest import Manifest

    rules = load_convention(ROOT / "config" / "convention.yaml").files
    library = folder / "Library"
    for number in range(FILES):
        file = library / f"Group {number % 40}" / f"Kind {number % 7}" / f"Part {number:05d}.ipt"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"%d" % number * 200)
    workspace = Workspace(folder)
    notes = ProjectNotes(project="library", folder="Library", kind=ProjectKind.LIBRARY)

    def shown(found):
        return sorted((key, file.sha256) for key, file in found[0].items())

    times.measure("client: first look at 4000 files", lambda: workspace.scan(notes, rules), 3, shown=shown)
    files, seen = workspace.scan(notes, rules)
    notes = notes.model_copy(update={"files": sorted(files.values(), key=lambda f: f.path), "seen": seen})
    times.measure("client: look again, nothing changed", lambda: workspace.scan(notes, rules), 5, shown=shown)
    times.measure("client: save the notes", lambda: workspace.save(notes), 5)
    times.measure("client: load the notes", lambda: workspace.load("library"), 5, shown=lambda n: n == notes)

    def manifest():
        return Manifest(project="library", folder="Library", base_version=None, top_assembly=None,
                        files=list(files.values()))  # fmt: skip

    times.measure("manifest of 4000 files: check and hash", lambda: manifest().sha256(), 5)


def measure_starts(times: Times, folder: Path) -> None:
    """With Python's compiled files kept, as on a normal PC. Some tools switch those off for what they run."""
    kept = {name: value for name, value in os.environ.items() if name != "PYTHONDONTWRITEBYTECODE"}
    kept["PYTHONPYCACHEPREFIX"] = str(folder)
    for name in ("client.cli", "client.window.main", "server.api.app", "host.__main__"):
        command = [sys.executable, "-c", f"import plank.{name}"]
        subprocess.run(command, check=True, env=kept)
        times.measure(
            f"start: plank.{name}", lambda: subprocess.run(command, check=True, env=kept).returncode, 9
        )


def compare(before: dict, after: dict) -> int:
    different, slower = [], []
    print(f"{'':52} {'before ms':>10} {'after ms':>10} {'faster':>8}")
    for name, old in before.items():
        new = after.get(name)
        if new is None:
            print(f"{name:52} missing afterwards")
            continue
        ratio = old["median_ms"] / new["median_ms"]
        note = "" if old["result"] == new["result"] else "   DIFFERENT RESULT"
        if note:
            different.append(name)
        if ratio < 5:
            slower.append(name)
        print(f"{name:52} {old['median_ms']:10.2f} {new['median_ms']:10.2f} {ratio:7.1f}x{note}")
    print(f"\n{len(different)} different results, {len(slower)} of {len(before)} less than 5 times as fast")
    return 1 if different else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("out", nargs="?")
    parser.add_argument(
        "--design", nargs="+", type=Path, default=[ROOT / "tests" / "fixtures" / "extraction"]
    )
    parser.add_argument("--compare", nargs=2, type=Path)
    parser.add_argument("--only", choices=["server", "client", "starts"])
    options = parser.parse_args()
    if options.compare:
        return compare(*(json.loads(file.read_text(encoding="utf-8")) for file in options.compare))
    times = Times()
    designs = [
        next(f for f in (d / "extraction.json", d / "robot.json") if f.is_file()) for d in options.design
    ]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        if options.only in (None, "server"):
            measure_server(times, Path(temporary) / "server", designs)
        if options.only in (None, "client"):
            measure_client(times, Path(temporary) / "client")
        if options.only in (None, "starts"):
            measure_starts(times, Path(temporary) / "compiled")
    if options.out:
        Path(options.out).write_text(json.dumps(times.results, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
