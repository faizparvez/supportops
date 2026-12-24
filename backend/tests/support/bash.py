"""Find a usable bash for tests that run the repo's shell scripts.

Shared by the M0b script tests and the deploy-script tests, so both pick the same bash.
"""

import shutil
import sys
from pathlib import Path


def find_bash() -> str | None:
    """Git Bash on Windows (never WSL's System32 bash, which can't see this process's files)."""
    found = shutil.which("bash")
    if found and "system32" not in found.lower() and "windowsapps" not in found.lower():
        return found
    if sys.platform == "win32":
        candidates = [Path(r"C:\Program Files\Git\bin\bash.exe")]
        git = shutil.which("git")
        if git:
            root = Path(git).resolve().parents[1]
            candidates[:0] = [root / "bin" / "bash.exe", root / "usr" / "bin" / "bash.exe"]
        for candidate in candidates:
            if candidate.exists():
                return str(candidate)
    return None
