"""python -m plank.sim run: simulate one version of a design with the team's program in charge.

    python -m plank.sim run --settings simulation.yaml --seconds 5 -- python my_robot.py

The extraction comes from a file (--extraction), or from the Plank server: --server and a token in the
environment variable PLANK_TOKEN (a Files token from the Tokens page). Results go to --out: run.csv and
report.txt.
"""

import argparse
import os
import sys
from pathlib import Path

from pydantic import ValidationError

from plank.shared.extraction import Extraction
from plank.sim.builder import CannotBuild, build
from plank.sim.program import run, write_csv
from plank.sim.runner import Simulation
from plank.sim.settings import load_settings


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m plank.sim", description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    go = commands.add_parser("run", help="simulate with the team's program in charge")
    go.add_argument("--settings", type=Path, required=True, help="simulation.yaml")
    go.add_argument("--extraction", type=Path, help="extraction.json; otherwise it comes from --server")
    go.add_argument("--server", help="the Plank server's address, such as https://plank.example.ts.net")
    go.add_argument("--seconds", type=float, default=5.0, help="simulated time")
    go.add_argument("--time-limit", type=float, default=120.0, help="real seconds the program gets in all")
    go.add_argument("--out", type=Path, default=Path("simulation-results"))
    go.add_argument("program", nargs=argparse.REMAINDER, help="the command that starts the team's program")
    options = parser.parse_args(arguments)
    program = options.program[1:] if options.program[:1] == ["--"] else options.program
    if not program:
        parser.error("give the command that starts the program after --")
    try:
        settings = load_settings(options.settings)
        extraction = _extraction(options, settings)
        model = build(extraction, settings)
    except (OSError, ValidationError, CannotBuild, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    try:
        result = run(Simulation(model), program, options.seconds, options.time_limit, options.out)
    except OSError as error:
        print(f"{program[0]} cannot be started: {error.strerror}.", file=sys.stderr)
        return 1
    write_csv(result, options.out / "run.csv")
    report = _report(settings, model, result)
    (options.out / "report.txt").write_text(report, encoding="utf-8")
    print(report)
    return 0 if result.problem is None else 1


def _extraction(options, settings) -> Extraction:
    if options.extraction:
        return Extraction.model_validate_json(options.extraction.read_bytes())
    if not options.server or not os.environ.get("PLANK_TOKEN"):
        raise ValueError(
            "Give --extraction, or --server with a token in the environment variable PLANK_TOKEN."
        )
    import httpx

    address = f"/api/projects/{settings.project}/cache/{settings.version}/extraction.json"
    headers = {"Authorization": f"Bearer {os.environ['PLANK_TOKEN']}"}
    with httpx.Client(base_url=options.server, headers=headers, timeout=60, trust_env=False) as http:
        try:
            reply = http.get(address)
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise ValueError(f"{options.server} cannot be reached ({type(error).__name__}).") from None
    if reply.status_code != 200:
        raise ValueError(f"The server did not give the extraction (status {reply.status_code}).")
    return Extraction.model_validate_json(reply.content)


def _report(settings, model, result) -> str:
    lines = [f"Simulation of {settings.project} {settings.version}", ""]
    lines += [f"- {note}" for note in model.notes]
    lines += ["", f"Simulated {result.rows[-1]['t']:g} s." if result.rows else "Nothing was simulated."]
    if result.rows:
        lines += [f"- {joint.name} ends at {result.rows[-1][joint.name]:.3f}" for joint in model.joints]
    if result.unknown:
        named = ", ".join(sorted(result.unknown))
        lines += ["", f"The program also gave duties for motors that move no joint here: {named}"]
    if result.problem:
        lines += ["", f"Stopped early: {result.problem}"]
    if result.errors.strip():
        lines += ["", "The program's error output (the end of it):", result.errors.strip()]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
