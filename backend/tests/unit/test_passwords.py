"""Password hashing, and the equal-work rule for accounts that don't exist (AC11, R14, R44)."""

import threading

import pytest

from supportops.auth import passwords


# AC11
async def test_hash_is_argon2_and_verifies_only_the_right_password() -> None:
    hashed = await passwords.hash_password("correct horse battery staple")

    assert hashed.startswith("$argon2")
    assert "correct horse" not in hashed
    assert await passwords.verify_password("correct horse battery staple", hashed) is True
    assert await passwords.verify_password("wrong", hashed) is False


async def test_same_password_gets_a_different_salt_each_time() -> None:
    assert await passwords.hash_password("same") != await passwords.hash_password("same")


# R44 (a missing hash costs one verification, like a wrong password)
async def test_no_hash_runs_one_verification_and_is_false(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real = passwords._PASSWORD_HASH.verify

    def spy(password: str, password_hash: str) -> bool:
        calls.append(password_hash)
        return real(password, password_hash)

    monkeypatch.setattr(passwords._PASSWORD_HASH, "verify", spy)

    assert await passwords.verify_password("anything", None) is False
    assert calls == [passwords.DUMMY_HASH]


# R44 (even if the dummy somehow matched, "no hash" must never log anyone in)
async def test_no_hash_is_false_even_if_the_dummy_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(passwords._PASSWORD_HASH, "verify", lambda _password, _hash: True)

    assert await passwords.verify_password("anything", None) is False


# R44 (different parameters would take a different time; this fails if pwdlib's defaults change)
def test_dummy_hash_has_the_current_hashers_parameters() -> None:
    hasher = passwords._PASSWORD_HASH.current_hasher

    assert hasher.check_needs_rehash(passwords.DUMMY_HASH) is False


async def test_hashing_runs_off_the_event_loop_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[int] = []

    def spy(_password: str, _hash: str) -> bool:
        threads.append(threading.get_ident())
        return False

    monkeypatch.setattr(passwords._PASSWORD_HASH, "verify", spy)
    await passwords.verify_password("anything", None)

    assert threads and threads[0] != threading.get_ident()
