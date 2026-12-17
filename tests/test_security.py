from ops.security import hash_password, verify_credentials, verify_password


def test_hash_password_roundtrip() -> None:
    encoded = hash_password(
        "correct horse battery staple",
        iterations=100_000,
        salt=b"0123456789abcdef",
    )
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong password", encoded)


def test_verify_password_rejects_malformed() -> None:
    assert not verify_password("anything", "not-a-hash")
    assert not verify_password("anything", "bcrypt:100000:abc:def")
    assert not verify_password("anything", "pbkdf2_sha256:1:abc:def")


def test_verify_credentials_with_and_without_username() -> None:
    encoded = hash_password(
        "correct horse battery staple",
        iterations=100_000,
        salt=b"0123456789abcdef",
    )
    assert verify_credentials("owner", "correct horse battery staple", "owner", encoded)
    assert verify_credentials(
        "OWNER", "correct horse battery staple", "Owner", encoded
    )
    assert not verify_credentials("intruder", "correct horse battery staple", "owner", encoded)
    assert not verify_credentials("owner", "wrong password", "owner", encoded)
    assert verify_credentials("", "correct horse battery staple", "", encoded)
