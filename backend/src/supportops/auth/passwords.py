"""argon2 password hashing, kept off the event loop."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

from pwdlib import PasswordHash

_PASSWORD_HASH = PasswordHash.recommended()

# Two threads: argon2 uses 64 MiB per hash, so this also caps the memory parallel logins can use.
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="argon2")

# Hash of a discarded random password, with the same cost as a real one. Checked when there is no
# account, so response time doesn't reveal which accounts exist (R44).
DUMMY_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$s/8yvdMM1DzcGtvaenZxqA$pGtCMZ"
    "sW5LpwCINH8tykVkD2CWyfbgaebByDf7mDtzk"
)


async def hash_password(password: str) -> str:
    """Hash a new password with argon2 and a random salt."""
    return await asyncio.get_running_loop().run_in_executor(_POOL, _PASSWORD_HASH.hash, password)


async def verify_password(password: str, password_hash: str | None) -> bool:
    """Check a login. With no hash it does the same work against DUMMY_HASH, then says no."""
    matches = await asyncio.get_running_loop().run_in_executor(
        _POOL, _PASSWORD_HASH.verify, password, password_hash or DUMMY_HASH
    )
    return matches and password_hash is not None
