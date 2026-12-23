# shared

Schemas and rules used by every component. The only package the others may all import.

Modules:
- `schema.py`: base class, `NotExtracted`, and `canonical_json`, the only way to write a schema to a file
- `paths.py`: refuses file paths that are unsafe or that Windows cannot hold
- `manifest.py`: version manifest (paths, sizes, SHA-256, base version, top assembly, library versions)
- `jobs.py`: job types, states and the messages between server and host
- `api.py`: messages between the server and the file manager
- `extraction.py`: structured CAD data, the contract between host, server and sim
- `edits.py`: typed edit operations, and the edit job's order and result (docs/edits.md)
- `convention.py`: loads and applies `config/convention.yaml`; used by both client and host
- `gears.py`: works out gear ratios from a reading; settings in `config/gears.yaml`, which only the host gets
- `units.py`: the only place units are converted
- `log.py`: `start_logging`, called first by every program

Rules:
- Never hard-code a naming rule, folder name or robot term. They come from `config/convention.yaml`.
- No imports from other Plank packages, no network, no Windows-only libraries.
- A schema change affects every component. Update its fixtures and all its users in the same change.
