# ADR-0001: Python 3.13 managed with uv

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: corrected the 3.14 compatibility claims; the decision is unchanged)

## Context

The machine has Python 3.14.10 installed. An earlier draft of this ADR said Presidio and onnxruntime block 3.14. **That is no longer true:**

- `presidio-analyzer` 2.2.366 requires `>=3.11,<3.15`, so 3.14 is allowed.
- `onnxruntime` 1.32.0 ships cp314 wheels for Windows.
- spaCy 3.8.18 and fastembed 0.9.1 support 3.14.

So 3.14 is **viable**. However, this project depends on a large set of packages and must install cleanly on three platforms: `win_amd64` (dev), `linux/amd64` (Render) and `linux/arm64` (Oracle fallback, ADR-0023). The set includes LangGraph and the LangChain provider packages, Ragas, spaCy model wheels, and onnxruntime. Support for 3.14 across all of these is newer. All of them have had longer exposure on 3.13.

CLAUDE.md also requires pinned, reproducible dependencies and a `venv/` at the repo root.

## Options considered

1. **Python 3.13 + uv.** Conservative: the most mature wheel coverage across the whole set and all three platforms. uv installs the interpreter itself and writes a cross-platform `uv.lock`.
2. **Python 3.14 + uv.** Newest, and now supported by the key packages named above. Risk: a less common transitive dependency, or an `arm64` wheel, may lag. That would only show up at scaffold or deploy time.

(For tooling, pip + pip-tools was also considered and rejected: slower, needs a separate interpreter install, and its lockfiles are per platform.)

## Decision

Use **Python 3.13** as the conservative choice, managed by **uv**:

- `pyproject.toml` declares dependencies, and `uv.lock` pins them.
- The environment lives at `venv/` (`UV_PROJECT_ENVIRONMENT=venv`), so `venv/Scripts/python -m …` keeps working.
- The existing 3.14 `venv/` gets recreated.

## Consequences and tradeoffs

- Every dependency added must have cp313 wheels for `win_amd64`, `linux/amd64` and `linux/arm64`.
- Developers need uv installed (a single binary, Windows-native).
- We stay one minor version behind latest, by choice rather than necessity.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | uv and CPython are open source. |
| CPU / Windows laptop | Native Windows binaries, no WSL needed. |
| Hiring signal | uv + lockfile is the current Python standard. |
| Explainable | "Pick the version every dependency has been tested on longest; lock it." |

## Revisit when

At scaffold time, run a trial `uv lock` / `uv sync` with Python 3.14 for all three target platforms. If every dependency resolves to wheels, a later ADR may supersede this one and move to 3.14.

## Sources

- https://pypi.org/project/presidio-analyzer (2.2.366: `Requires-Python >=3.11,<3.15`)
- https://pypi.org/project/onnxruntime (1.32.0: cp314 Windows wheels)
- https://pypi.org/project/SpaCy/ (3.8.18)
- https://pypi.org/project/fastembed (0.9.1)
