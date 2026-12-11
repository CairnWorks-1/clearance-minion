# linkcard (sample project)

A deliberately small project used to demonstrate Clearance. It has a realistic
mix of dependency licenses: permissive (requests, tabulate), weak copyleft
(chardet, certifi), strong copyleft at runtime (Unidecode), dual licensing
(text-unidecode, python-dateutil), a BSD package whose metadata does not name
the variant (prompt_toolkit), and a GPL development tool (yamllint).

```bash
uv venv .venv && uv pip install -p .venv/bin/python -r pyproject.toml --group dev
```
