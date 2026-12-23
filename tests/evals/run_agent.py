"""Asks Plank's own agent questions with known answers. Needs the local model on this computer.

    python tests/evals/run_agent.py tune
    python tests/evals/run_agent.py final --save results.json
    python tests/evals/run_agent.py final --cad FOLDER --questions FILE.yaml
    python tests/evals/run_agent.py tune --settings config/host.local.yaml   (the worker's own model)

Right: the known value, or no answer where the cache has none. Missed: no answer although the cache has one.
Wrong: anything else that was shown as an answer. That is the one that must not happen.
"""

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import yaml
from eval_robot import eval_robot, folder

from plank.host.model import LocalModel, from_settings
from plank.host.settings import load_settings
from plank.server.context import agent


def verdict(question: dict, answer: agent.Answer) -> str:
    shown = answer.text
    if question.get("none"):
        fine = question.get("or_has")
        if not answer.found or fine and all(re.search(p, shown, re.I) for p in fine):
            return "right"
        return "WRONG"
    if not answer.found:
        return "missed"
    if any(re.search(p, shown, re.I) for p in question.get("lacks", [])):
        return "WRONG"
    return "right" if all(re.search(p, shown, re.I) for p in question["has"]) else "WRONG"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    options = argparse.ArgumentParser()
    options.add_argument("part", choices=["tune", "final"])
    options.add_argument("--cad", type=Path)
    options.add_argument("--questions", type=Path, default=Path(__file__).with_name("questions.yaml"))
    options.add_argument("--model", default="qwen3.5-4b")
    options.add_argument("--settings", type=Path, help="a host settings file: its model instead of --model")
    options.add_argument("--save", type=Path)
    options.add_argument("--only", default="", help="only questions that hold this text")
    given = options.parse_args()
    cad = folder(given.cad) if given.cad else eval_robot()
    model = (
        from_settings(load_settings(given.settings))
        if given.settings
        else LocalModel("http://127.0.0.1:11434", given.model)
    )
    questions = yaml.safe_load(given.questions.read_text(encoding="utf-8"))[given.part]
    count, times, saved = Counter(), [], []
    for question in (q for q in questions if given.only in q["ask"]):
        started = time.monotonic()
        answer = agent.ask(cad, lambda messages, form: model.reply(messages, form), "demo", question["ask"])
        seconds = time.monotonic() - started
        result = verdict(question, answer)
        count[result] += 1
        times.append(seconds)
        print(f"{result:7}{seconds:5.1f} s  {question['ask']}\n{'':16}{answer.text}", flush=True)
        for line in [*answer.calculations, *(f"rejected: {why}" for why in answer.rejected)]:
            print(f"{'':16}{line}")
        saved.append({"ask": question["ask"], "result": result, "seconds": seconds, "answer": answer.text})
    print(dict(count), f"middle time {sorted(times)[len(times) // 2]:.0f} s, longest {max(times):.0f} s")
    if given.save:
        given.save.write_text(json.dumps(saved, indent=1, ensure_ascii=False), encoding="utf-8")
    model.unload()


if __name__ == "__main__":
    main()
