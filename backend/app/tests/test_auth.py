import uuid

from sqlmodel import Session, SQLModel, create_engine

from app.auth_utils import (
    create_refresh_token_raw,
    get_password_hash,
    save_refresh_token,
    validate_refresh_token,
    verify_password,
)
from app.models import User

# bcrypt hash of "correct horse" written by passlib 1.7.4, which the app used until v2.9.32.
_PASSLIB_HASH = "$2b$12$gcj2pStEE9S3qrLhFh1Ex.jlNvrV4B6BLNMpqGQcqGvp/CepTPCtO"


def test_password_hashing() -> None:
    """
    Test that password hashing and verification works correctly.
    """
    password = "secret_password"
    hashed = get_password_hash(password)
    assert verify_password(password, hashed) is True
    assert verify_password("wrong_password", hashed) is False

def test_token_creation() -> None:
    """
    Test token creation (logic only, requires settings mock or env).
    """
    from datetime import timedelta
    from app.auth_utils import create_access_token
    
    token = create_access_token(
        data={"sub": "test_user"}, 
        expires_delta=timedelta(minutes=10)
    )
    assert isinstance(token, str)
    assert len(token) > 0


def test_password_hash_from_passlib_still_verifies() -> None:
    """Accounts created before the move to plain bcrypt can still log in."""
    assert verify_password("correct horse", _PASSLIB_HASH) is True
    assert verify_password("wrong horse", _PASSLIB_HASH) is False


def test_password_longer_than_bcrypt_limit() -> None:
    """The API accepts 256 characters, but bcrypt raises above 72 bytes if not cut."""
    password = "ж" * 200
    assert verify_password(password, get_password_hash(password)) is True


def test_refresh_token_survives_database_round_trip() -> None:
    """SQLite stores no timezone, so the expiry must still compare with an aware 'now'."""
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    user_id = str(uuid.uuid4())
    raw = create_refresh_token_raw()
    with Session(engine) as session:
        session.add(User(id=user_id, username="tester", email="tester@example.com"))
        save_refresh_token(session, user_id, raw)
        session.commit()

    with Session(engine) as session:
        pair = validate_refresh_token(session, raw)
        assert pair is not None
        assert pair[0].id == user_id
        assert validate_refresh_token(session, "unknown-token") is None
    engine.dispose()
