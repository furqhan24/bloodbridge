# Contributing to BloodBridge

Follow these workflow rules so teammates do not overwrite each other's work or accidentally leak secrets:

1. **Branch per person:** Create a dedicated feature branch for each task using `feature/<name>` (for example, `git checkout -b feature/dashboard`).
2. **Pull requests into `main`:** Open a pull request into `main` when your work is ready. Do not commit directly to `main` once the repository is shared.
3. **Never commit `.env` or the database:** Keep `.env`, `bloodbridge.db*`, `venv/`, and `.crewai/` out of Git. Never paste real API keys, tokens, or passwords into code, docs, or issues.
4. **Run tests before opening a PR:** Run `python -m pytest tests/` and confirm all tests pass before opening a pull request.
5. **Restart Streamlit after backend edits:** Always restart `streamlit run app.py` after changing `tools.py`, `agents.py`, or `database.py` so the running server reloads the updated modules.
6. **Coordinate core file edits:** Only **one person at a time** should edit `tools.py` or `agents.py` to avoid merge conflicts in the safety rules and agent definitions.
7. **No unapproved split-order work:** Do **not** start implementing split-order support across multiple banks without a team decision first.
