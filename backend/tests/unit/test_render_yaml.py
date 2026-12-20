"""Plain-text checks on render.yaml (no YAML library: avoids a new dependency for one test)."""

from pathlib import Path

RENDER_YAML = Path(__file__).resolve().parents[3] / "render.yaml"


def _env_var_blocks(text: str) -> list[str]:
    """Split the envVars list into one text block per `- key:` entry."""
    blocks: list[str] = []
    for line in text.splitlines():
        if line.strip().startswith("- key:"):
            blocks.append(line)
        elif blocks and line.startswith(" " * 8):  # continuation lines of the current entry
            blocks[-1] += "\n" + line
    return blocks


def test_render_yaml() -> None:
    """The Blueprint stays on the free plan, checks /health, and never holds a secret value."""
    text = RENDER_YAML.read_text(encoding="utf-8")

    assert "plan: free" in text
    assert "healthCheckPath: /health" in text
    assert "runtime: image" in text
    assert 'value: "1"' in text  # ONNX_THREADS=1 on 0.1 CPU

    blocks = _env_var_blocks(text)
    secret_blocks = [b for b in blocks if "sync: false" in b]
    assert {b.split()[2] for b in secret_blocks} == {
        "JWT_SECRET",
        "IP_HASH_SECRET",
        "SPIKE_ENABLED",
        "RERANKER_ENABLED",
    }
    for block in secret_blocks:
        assert "value:" not in block, f"sync: false entry has a value:\n{block}"
