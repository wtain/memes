"""The Android sign-in server nonce (auth A7a): stateless, HMAC-signed, 10 minutes. No network, no database."""
from Backend.app.auth.android_nonce import issue_nonce, nonce_valid

SECRET = "test-state-secret-" + "s" * 32
T = 1_800_000_000


def _flip(text: str, index: int) -> str:
    ch = text[index]
    replacement = "1" if ch != "1" else "2"
    if not ch.isdigit():
        replacement = "A" if ch != "A" else "B"
    return text[:index] + replacement + text[index + 1:]


def test_issued_nonce_is_valid():
    nonce = issue_nonce(SECRET, T)
    assert nonce_valid(nonce, SECRET, T + 1)
    ts, rand, mac = nonce.split(".")
    assert ts == str(T) and len(rand) == 22 and len(mac) == 43
    assert "=" not in nonce
    assert issue_nonce(SECRET, T) != nonce          # 16 random bytes each time


def test_nonce_expires_after_600_seconds():
    nonce = issue_nonce(SECRET, T)
    assert nonce_valid(nonce, SECRET, T + 600)
    assert not nonce_valid(nonce, SECRET, T + 601)


def test_future_nonce_beyond_60s_is_invalid():
    nonce = issue_nonce(SECRET, T)
    assert nonce_valid(nonce, SECRET, T - 60)
    assert not nonce_valid(nonce, SECRET, T - 61)


def test_tampered_nonce_is_invalid():
    nonce = issue_nonce(SECRET, T)
    ts, rand, mac = nonce.split(".")
    for part_index, part in enumerate((ts, rand, mac)):
        for index in (0, len(part) - 1):
            parts = [ts, rand, mac]
            parts[part_index] = _flip(part, index)
            tampered = ".".join(parts)
            assert tampered != nonce
            assert not nonce_valid(tampered, SECRET, T + 1), (part_index, index)


def test_nonce_from_other_secret_is_invalid():
    nonce = issue_nonce("another-secret-" + "z" * 32, T)
    assert not nonce_valid(nonce, SECRET, T + 1)


def test_none_and_garbage_are_invalid():
    nonce = issue_nonce(SECRET, T)
    for bad in (None, "", "a.b", "a.b.c", "x" * 2000, nonce + "." + "x", nonce + " ", "-1" + nonce[len(str(T)):],
                123, b"bytes"):
        assert not nonce_valid(bad, SECRET, T + 1), bad
    assert not nonce_valid(nonce, "", T + 1)


def test_non_ascii_digit_timestamp_is_invalid_and_does_not_raise():
    _ts, rand, mac = issue_nonce(SECRET, T).split(".")
    assert nonce_valid("\u0661\u0662\u0663." + rand + "." + mac, SECRET, T + 1) is False   # Arabic-Indic digits
