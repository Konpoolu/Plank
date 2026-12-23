# evals

Questions with known answers for Plank's own agent. They need the local model, so GitHub does not run them.
`python tests/evals/run_agent.py tune` or `final` (docs/agent.md). `--cad FOLDER --questions FILE` asks about real example caches.

- `tune` questions may be used to improve the agent. `final` ones may not: look at them only to record a result.
- Never weaken or remove a question because the agent fails it. Record every run in docs/agent-results.md.
- Questions about real CAD stay in `data/`, outside git.
- `run_document_check.py` checks the invented documents in `documents/` with the redacting model (docs/redaction.md).
  `documents/planted.yaml` lists what each must not let out; the leak test uses them too. Record runs in
  docs/redaction-results.md. Never run either while Inventor reads.
- `leak_server.py` and `leak_check.py` run the leak test with the real Claude Code (docs/redaction-results.md):
  never against the live server.
