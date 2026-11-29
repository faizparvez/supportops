# eval/

Evaluation harness (ADR-0020, `docs/03-eval-plan.md`). Empty until M3, which adds the first
golden retrieval set.

Planned layout:

- `datasets/`: committed, versioned test sets (retrieval with known sources, action scenarios, attacks)
- `metrics/`: metric implementations
- `run.py`: entrypoint, `venv/Scripts/python eval/run.py`
- `cache/`: run outputs (gitignored)

Eval-only dependencies go in the `eval` dependency group: `uv add --group eval <pkg>`.
