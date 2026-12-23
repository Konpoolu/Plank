# portal

Web pages served by the Plank server: HTML templates (Jinja2), plain CSS, and small plain JavaScript
files where a page needs them. No framework, no Node and no build step.

- `templates/`: pages; `static/`: CSS and JavaScript

Built: the first page, which is also the system status, tokens, Ask (`/ask`, no JavaScript), and a design's versions,
changes and violations (`design_pages.py`), and proposed edits (`proposal_pages.py`, docs/edits.md). Planned: simulation.

Rules:
- Pages call the same functions as the API. Do not put logic in templates.
- Keep template auto-escaping on. Show CAD text and model output as text, never as raw HTML.
- Always show which CAD version is on screen, and warn when a newer push is pending or failed.
- Show the citation with every agent answer.
- Pages that show a design's CAD are for people only (`only_people`): an AI tool's token must not get around
  `ai_projects`.
- Protect every form that changes something against cross-site requests.
- No external fonts, scripts or analytics. The portal must work without internet access.
