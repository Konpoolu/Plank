# tests

- `unit/`: mirrors `src/plank`. No Inventor, network or LLM.
- `inventor/`: for tests marked `inventor`, which run only on the Windows host, with an
  invented robot that Inventor builds first (`invented_robot.py`). GitHub cannot run them
- `evals/` (planned): agent accuracy and redaction leak tests; need a local model
- `e2e/`: a real server, real clients and the real worker with a pretend reading, in temporary folders
  (`plank_lab.py`), up to the answer that an AI tool gets
- `fixtures/extraction/`: invented structured data and its expected Markdown. `make_robot.py` writes the JSON;
  change the robot there, not in the JSON. Then `expected/make_expected.py` rewrites the Markdown
- `fixtures/cad/` (planned): small reference assembly with values measured by hand

Rules:
- Never put real project CAD or values in fixtures. This repository is pushed to GitHub.
  Use the invented project `27ABC`.
- When expected Markdown changes, read the difference before accepting it.
- Agent evaluations must include questions the cache cannot answer.
- Never weaken an evaluation to make it pass.
