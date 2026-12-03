"""Each household's PDF passwords open its own uploads and nobody else's (plan W26).

The acceptance criterion: household A's password does not unlock B's upload.
The passwords are stored encrypted with ``LIBRARY_SECRET_KEY``, never read back
out of the API, and replaced as a whole by a household admin. The env list from
before counts for household 1 alone, for one release.
"""

import hashlib
import io
import uuid
from collections.abc import Iterator
from pathlib import Path

import pikepdf
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from library.cli import app
from library.config import get_settings
from library.models import HouseholdRole
from tests.conftest import AuthUser, OpenClient, create_user, fetch_all
from tests.ocr_fixtures import encrypt_pdf, make_text_pdf
from tests.test_cli import cli_data_dir, cli_database_url, runner  # noqa: F401  (fixtures)
from tests.test_tenancy_context import execute

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]

PASSWORD_A: str = "fixture-household-a-pw"
PASSWORD_B: str = "fixture-household-b-pw"


@pytest.fixture
def secret_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("LIBRARY_SECRET_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _household_of(database_url: str, user: AuthUser, role: HouseholdRole) -> int:
    [(household_id,)] = execute(
        database_url,
        "INSERT INTO households (name) VALUES (:n) RETURNING id",
        n=f"Passwords {uuid.uuid4().hex[:8]}",
    )
    execute(
        database_url,
        "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, :r)",
        h=household_id,
        u=user.id,
        r=role.value,
    )
    return int(household_id)


def _working_in(client_for: OpenClient, user: AuthUser, household_id: int) -> TestClient:
    client = client_for(user)
    switched = client.post("/api/auth/active-household", json={"household_id": household_id})
    assert switched.status_code == 200, switched.text
    return client


def _locked_pdf(tmp_path: Path, password: str) -> bytes:
    plain = make_text_pdf(
        tmp_path / f"plain-{uuid.uuid4().hex[:6]}.pdf", lines=[f"Factuur {uuid.uuid4().hex}"]
    ).read_bytes()
    return encrypt_pdf(plain, user_password=password)


def _stored(tmp_path: Path, household_id: int, sha: str) -> bytes:
    return (
        tmp_path / "households" / str(household_id) / "originals" / sha[0:2] / sha[2:4] / sha
    ).read_bytes()


def _opens_without_password(content: bytes) -> bool:
    try:
        with pikepdf.open(io.BytesIO(content)):
            return True
    except pikepdf.PasswordError:
        return False


def _ciphertexts(database_url: str, household_id: int) -> list[str]:
    return [
        str(row[0])
        for row in fetch_all(
            database_url,
            "SELECT ciphertext FROM household_pdf_passwords WHERE household_id = :h "
            "ORDER BY position",
            h=household_id,
        )
    ]


@pytest.fixture
def two_households(
    client_for: OpenClient, api_database_url: str, secret_key: str
) -> tuple[TestClient, int, TestClient, int]:
    """A and B, each with an admin working in it and its own password stored."""
    admin_a, admin_b = create_user(api_database_url), create_user(api_database_url)
    a = _household_of(api_database_url, admin_a, HouseholdRole.ADMIN)
    b = _household_of(api_database_url, admin_b, HouseholdRole.ADMIN)
    client_a = _working_in(client_for, admin_a, a)
    client_b = _working_in(client_for, admin_b, b)
    for client, password in ((client_a, PASSWORD_A), (client_b, PASSWORD_B)):
        stored = client.put("/api/household/pdf-passwords", json={"passwords": [password]})
        assert stored.status_code == 200, stored.text
    return client_a, a, client_b, b


# ------------------------------------------------------------------ ingest


def test_a_household_s_password_opens_its_own_upload_and_not_another_s(
    two_households: tuple[TestClient, int, TestClient, int], tmp_path: Path
) -> None:
    client_a, a, client_b, b = two_households

    own = client_a.post(
        "/api/documents",
        files={"file": ("own.pdf", _locked_pdf(tmp_path, PASSWORD_A), "application/pdf")},
    )
    locked_with_a = _locked_pdf(tmp_path, PASSWORD_A)
    other = client_b.post(
        "/api/documents", files={"file": ("other.pdf", locked_with_a, "application/pdf")}
    )

    assert own.status_code == 201, own.text
    assert _opens_without_password(_stored(tmp_path, a, own.json()["sha256"]))
    assert other.status_code == 201, other.text
    # B has no such password: the upload is stored as it came, still locked.
    assert other.json()["sha256"] == hashlib.sha256(locked_with_a).hexdigest()
    assert not _opens_without_password(_stored(tmp_path, b, other.json()["sha256"]))


def test_the_env_list_counts_for_household_1_alone(
    client_for: OpenClient,
    api_database_url: str,
    secret_key: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIBRARY_PDF_UNLOCK_PASSWORDS", "fixture-env-pw")
    get_settings.cache_clear()
    user = create_user(api_database_url)
    elsewhere = _household_of(api_database_url, user, HouseholdRole.OWNER)
    in_1 = _working_in(client_for, user, 1)
    in_other = _working_in(client_for, user, elsewhere)

    first = in_1.post(
        "/api/documents",
        files={"file": ("one.pdf", _locked_pdf(tmp_path, "fixture-env-pw"), "application/pdf")},
    )
    locked = _locked_pdf(tmp_path, "fixture-env-pw")
    second = in_other.post("/api/documents", files={"file": ("two.pdf", locked, "application/pdf")})

    assert _opens_without_password(_stored(tmp_path, 1, first.json()["sha256"]))
    assert second.json()["sha256"] == hashlib.sha256(locked).hexdigest()


# ------------------------------------------------------------------ the API


def test_the_list_is_stored_encrypted_and_never_read_back(
    two_households: tuple[TestClient, int, TestClient, int], api_database_url: str
) -> None:
    client_a, a, _, _ = two_households

    replaced = client_a.put(
        "/api/household/pdf-passwords", json={"passwords": ["first-pw", "second-pw", "first-pw"]}
    )
    read = client_a.get("/api/household/pdf-passwords")

    assert replaced.status_code == 200, replaced.text
    assert replaced.json() == {"count": 2}
    assert read.json() == {"count": 2}
    stored = _ciphertexts(api_database_url, a)
    assert len(stored) == 2
    assert not any("pw" in ciphertext for ciphertext in stored)
    assert PASSWORD_A not in replaced.text + read.text


def test_an_empty_list_clears_it(
    two_households: tuple[TestClient, int, TestClient, int], api_database_url: str
) -> None:
    client_a, a, _, b = two_households
    cleared = client_a.put("/api/household/pdf-passwords", json={"passwords": []})
    assert cleared.json() == {"count": 0}
    assert _ciphertexts(api_database_url, a) == []
    assert len(_ciphertexts(api_database_url, b)) == 1


def test_only_a_household_admin_sets_them(
    client_for: OpenClient, api_database_url: str, secret_key: str
) -> None:
    member = create_user(api_database_url)
    household = _household_of(api_database_url, member, HouseholdRole.MEMBER)
    client = _working_in(client_for, member, household)

    refused = client.put("/api/household/pdf-passwords", json={"passwords": ["x"]})
    counted = client.get("/api/household/pdf-passwords")

    assert refused.status_code == 403
    assert counted.status_code == 403
    assert _ciphertexts(api_database_url, household) == []


@pytest.mark.parametrize(
    "body",
    [
        {"passwords": ["ok"], "extra": 1},
        {"passwords": ["   "]},
        {"passwords": [""]},
        {"passwords": ["x" * 257]},
        {"passwords": [f"pw-{i}" for i in range(51)]},
        {"passwords": "not-a-list"},
    ],
)
def test_a_list_it_cannot_store_is_refused(
    two_households: tuple[TestClient, int, TestClient, int],
    api_database_url: str,
    body: dict[str, object],
) -> None:
    client_a, a, _, _ = two_households
    before = _ciphertexts(api_database_url, a)
    response = client_a.put("/api/household/pdf-passwords", json=body)
    assert response.status_code == 422, response.text
    assert _ciphertexts(api_database_url, a) == before


def test_without_a_secret_key_nothing_is_stored_and_the_list_stays(
    two_households: tuple[TestClient, int, TestClient, int],
    api_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_a, a, _, _ = two_households
    before = _ciphertexts(api_database_url, a)
    monkeypatch.setenv("LIBRARY_SECRET_KEY", "")
    get_settings.cache_clear()

    response = client_a.put("/api/household/pdf-passwords", json={"passwords": ["new-pw"]})

    assert response.status_code == 503, response.text
    assert "LIBRARY_SECRET_KEY" in response.json()["detail"]
    assert _ciphertexts(api_database_url, a) == before


# ------------------------------------------------------------------ the operator's commands


def _seed_failed_pdf(database_url: str, content: bytes, household_id: int) -> int:
    """A failed PDF document of ``household_id``, its bytes stored under that household."""
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.pool import NullPool

    from library.models import Document, DocumentSource, DocumentStatus
    from library.storage import store

    async def _insert() -> int:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                document = Document(
                    sha256=hashlib.sha256(content).hexdigest(),
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    status=DocumentStatus.FAILED,
                    original_filename=f"{uuid.uuid4().hex[:6]}.pdf",
                    household_id=household_id,
                )
                session.add(document)
                await session.commit()
                return document.id
        finally:
            await engine.dispose()

    document_id = asyncio.run(_insert())
    store(content, household_id=household_id)
    return document_id


def test_the_sweep_tries_each_document_with_its_own_household_s_passwords(
    cli_data_dir: str,  # noqa: F811
    secret_key: str,
    tmp_path: Path,
) -> None:
    owner = create_user(cli_data_dir)
    a = _household_of(cli_data_dir, owner, HouseholdRole.OWNER)
    b = _household_of(cli_data_dir, owner, HouseholdRole.OWNER)
    _store_passwords(a, [PASSWORD_A])
    mine = _seed_failed_pdf(cli_data_dir, _locked_pdf(tmp_path, PASSWORD_A), a)
    theirs = _seed_failed_pdf(cli_data_dir, _locked_pdf(tmp_path, PASSWORD_A), b)

    listed = runner.invoke(app, ["sweep-encrypted"])

    assert listed.exit_code == 0, listed.output
    lines = {line.split("\t")[0]: line.split("\t")[-1] for line in listed.output.splitlines()}
    assert lines[str(mine)] == "unlockable"
    assert lines[str(theirs)] == "locked"
    assert PASSWORD_A not in listed.output


def _store_passwords(household_id: int, passwords: list[str]) -> None:
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.pool import NullPool

    from library.households.pdf_passwords import replace_passwords

    async def _store() -> None:
        settings = get_settings()
        engine = create_async_engine(settings.database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine) as session:
                await replace_passwords(session, household_id, passwords, settings)
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.run(_store())


def test_the_env_list_moves_into_household_1(
    cli_database_url: str,  # noqa: F811
    secret_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    execute(cli_database_url, "DELETE FROM household_pdf_passwords WHERE household_id = 1")
    monkeypatch.setenv("LIBRARY_PDF_UNLOCK_PASSWORDS", "env-one,env-two")
    get_settings.cache_clear()
    _store_passwords(1, ["env-two", "own-pw"])

    moved = runner.invoke(app, ["household", "import-pdf-passwords", "--household", "1"])
    again = runner.invoke(app, ["household", "import-pdf-passwords", "--household", "1"])

    assert moved.exit_code == 0, moved.output
    assert "added 1 of 2 password(s) to household 1; it has 3" in moved.output
    assert "added 0 of 2" in again.output
    assert "env-one" not in moved.output
    assert len(_ciphertexts(cli_database_url, 1)) == 3
    execute(cli_database_url, "DELETE FROM household_pdf_passwords WHERE household_id = 1")


def test_importing_needs_the_key(
    cli_database_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIBRARY_PDF_UNLOCK_PASSWORDS", "env-one")
    monkeypatch.setenv("LIBRARY_SECRET_KEY", "")
    get_settings.cache_clear()
    result = runner.invoke(app, ["household", "import-pdf-passwords", "--household", "1"])
    assert result.exit_code == 1
    assert "LIBRARY_SECRET_KEY is not set" in result.output


def test_the_operator_makes_a_key() -> None:
    result = runner.invoke(app, ["secret-key"])
    assert result.exit_code == 0, result.output
    Fernet(result.output.strip().encode())  # a valid key, or this raises


def test_importing_never_drops_a_password_stored_under_another_key(
    cli_database_url: str,  # noqa: F811
    secret_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    execute(cli_database_url, "DELETE FROM household_pdf_passwords WHERE household_id = 1")
    _store_passwords(1, ["stored-under-the-old-key"])
    before = _ciphertexts(cli_database_url, 1)
    monkeypatch.setenv("LIBRARY_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("LIBRARY_PDF_UNLOCK_PASSWORDS", "env-one")
    get_settings.cache_clear()

    result = runner.invoke(app, ["household", "import-pdf-passwords", "--household", "1"])

    assert result.exit_code == 1
    assert "does not decrypt" in result.output
    assert _ciphertexts(cli_database_url, 1) == before
    execute(cli_database_url, "DELETE FROM household_pdf_passwords WHERE household_id = 1")
