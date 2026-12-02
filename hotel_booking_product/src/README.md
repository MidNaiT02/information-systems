# Source code index

The working project predates this assignment's suggested `src/` convention and uses two
explicit source roots to preserve its existing imports, static-file URLs, and local run
workflow. `main.py` is the compatibility launcher. The canonical source code remains in these directories:

- `../backend/` — Python API, authentication, business rules, SQLite access, schema, QR,
  security, time and operations modules.
- `../frontend/` — HTML entry pages, vanilla JavaScript application, translations, CSS themes,
  room illustrations, music player and visualizers.
- `../run.py` — canonical application entry point (also invoked by `main.py`).

This index avoids duplicating production code under `src/`, which could drift from the modules
that the test suite and runtime actually import. Do not edit duplicate copies; work in
`backend/` and `frontend/`.
