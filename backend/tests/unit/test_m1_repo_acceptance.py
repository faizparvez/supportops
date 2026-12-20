"""Acceptance tests for spec 02 (M1): committed docs, settings and source-level rules.

Plain-text checks only, so they run without a database.

AC28 (R37): test_adr0024_records_same_origin_lax_and_csrf, test_adr0024_names_the_lines_it_changes,
            test_adr_index_lists_0024, test_changed_adrs_have_an_m1_revised_note
AC29 (R39): test_every_setting_is_named_in_env_example, test_backend_never_reads_os_environ
AC28 (R38): test_roadmap_has_conversations_and_messages_in_m3
AC27 (R36): test_frontend_has_no_hardcoded_api_origin
AC36 (R46): test_render_yaml_declares_both_secrets_without_values,
            test_render_yaml_has_no_database_url, test_readme_explains_the_production_database
R12: test_set_config_is_only_in_the_session_module, test_tenant_context_is_never_session_level
"""

import re
from pathlib import Path

import pytest

from supportops.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[3]
ADR_DIR = REPO_ROOT / "docs" / "adr"
BACKEND_SRC = REPO_ROOT / "backend" / "src"
ADR_0024 = "0024-same-origin-spa-lax-cookie.md"


def read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


# ---------- ADRs (AC28, R37) ----------


# AC28
def test_adr0024_records_same_origin_lax_and_csrf() -> None:
    text = read(f"docs/adr/{ADR_0024}")

    assert "**Status:** Accepted" in text
    assert "**Supersedes:**" in text and "ADR-0012" in text
    for phrase in ("SameSite=Lax", "X-CSRF-Token", "bound to the session", "one origin"):
        assert phrase in text, f"ADR-0024 does not mention {phrase!r}"


# AC28
def test_adr0024_names_the_lines_it_changes() -> None:
    rows = [line for line in read(f"docs/adr/{ADR_0024}").splitlines() if line.startswith("| [")]

    assert any("[0003]" in row and "Cross-origin" in row for row in rows)
    for adr in ("[0003]", "[0023]"):
        assert any(adr in row and "Cloudflare Pages" in row for row in rows), adr


# AC28
def test_adr_index_lists_0024() -> None:
    assert re.search(
        rf"^\| \[0024\]\({re.escape(ADR_0024)}\) \|.*\| Accepted",
        read("docs/adr/README.md"),
        flags=re.MULTILINE,
    )


# AC28
@pytest.mark.parametrize(
    ("number", "phrase"),
    [
        ("0003", "ADR-0024"),
        ("0012", "ADR-0024"),
        ("0013", "missing or empty"),
        ("0018", "`users`"),
        ("0023", "ADR-0024"),
    ],
)
def test_changed_adrs_have_an_m1_revised_note(number: str, phrase: str) -> None:
    (path,) = ADR_DIR.glob(f"{number}-*.md")
    notes = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("- **Revised:** 2026-12-20")
    ]

    assert any(phrase in note for note in notes), notes


# ---------- Settings (AC29, R39) ----------


# AC29
@pytest.mark.parametrize("field", sorted(Settings.model_fields))
def test_every_setting_is_named_in_env_example(field: str) -> None:
    assert re.search(rf"\b{field.upper()}\b", read(".env.example"))


# AC29
def test_backend_never_reads_os_environ() -> None:
    files = list(BACKEND_SRC.rglob("*.py"))
    assert files

    hits = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in files
        if re.search(r"\bos\.environ|\bgetenv\b", path.read_text(encoding="utf-8"))
    ]
    assert hits == [], f"read settings through config.py instead: {hits}"


# ---------- Tenant context (R12) ----------


def backend_sources() -> dict[str, str]:
    files = {
        path.relative_to(BACKEND_SRC / "supportops").as_posix(): path.read_text(encoding="utf-8")
        for path in BACKEND_SRC.rglob("*.py")
    }
    assert files
    return files


# R12 (one place to review; also proves the search finds something)
def test_set_config_is_only_in_the_session_module() -> None:
    assert [name for name, text in backend_sources().items() if "set_config(" in text] == [
        "db/session.py"
    ]


# R12 (a session-level setting would stay on the pooled connection for the next request)
def test_tenant_context_is_never_session_level() -> None:
    sources = backend_sources()

    calls = re.findall(r"set_config\(([^)]*)\)", sources["db/session.py"])
    assert calls and all(re.search(r",\s*true\s*$", call) for call in calls), calls
    for name, text in sources.items():
        assert not re.search(r"\bSET\s+(SESSION|ROLE|app\.)", text, re.IGNORECASE), name


# ---------- SPA (AC27, R36) ----------


# AC27 (relative URLs only: an absolute one would be cross-origin and lose the Lax cookie)
def test_frontend_has_no_hardcoded_api_origin() -> None:
    sources = [
        p for p in (REPO_ROOT / "frontend" / "src").rglob("*") if p.suffix in {".ts", ".tsx"}
    ]
    assert sources

    hits = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in sources
        if re.search(r"https?://|VITE_API_URL", path.read_text(encoding="utf-8"))
    ]
    assert hits == []


# ---------- Render (AC36, R46) ----------


# AC36
@pytest.mark.parametrize("name", ["JWT_SECRET", "IP_HASH_SECRET"])
def test_render_yaml_declares_both_secrets_without_values(name: str) -> None:
    entry = re.search(rf"- key: {name}\b.*\n((?: {{8}}.*\n?)+)", read("render.yaml"))

    assert entry, f"{name} is not declared"
    assert entry.group(1).split("#")[0].strip() == "sync: false"


# AC36 (Render has no database until the Oracle deploy, and the API never gets the owner URL)
def test_render_yaml_has_no_database_url() -> None:
    assert not re.search(r"key:\s*\w*DATABASE_URL", read("render.yaml"))


# ---------- Roadmap and README (AC28, AC36, R38) ----------


def milestone(number: str) -> str:
    """One milestone's section of the roadmap."""
    text = read("docs/02-roadmap.md")
    start = text.index(f"## {number}: ")
    return text[start : text.index("\n## ", start)]


# AC28
def test_roadmap_has_conversations_and_messages_in_m3() -> None:
    migrations = re.compile(r"[Mm]igrations? for .*`conversations`.*`messages`")

    assert migrations.search(milestone("M3"))
    assert not migrations.search(milestone("M1"))


# AC36
def test_readme_explains_the_production_database() -> None:
    text = read("README.md")
    section = text[text.index("## Production database setup") :]

    steps = ["CREATE ROLE supportops_app", "alembic", "supportops.seed"]
    positions = [section.index(step) for step in steps]
    assert positions == sorted(positions), "role first, then tables, then data"
