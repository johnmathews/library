"""Account tokens on their own: single use, expiry, purpose, digest only, and a race."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from library.accounts import tokens
from library.accounts.models import AccountToken, TokenPurpose
from library.auth.service import sha256_hex
from tests.conftest import create_user

pytestmark = pytest.mark.integration


@pytest.fixture
async def factory(system_database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(system_database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False, info={"system": True})
    await engine.dispose()


@pytest.fixture
def user_id(api_database_url: str) -> int:
    return create_user(api_database_url).id


async def _mint(
    factory: async_sessionmaker[AsyncSession], user_id: int, purpose: TokenPurpose
) -> str:
    async with factory() as session:
        raw = await tokens.mint(session, user_id, purpose, "a@example.com")
        await session.commit()
    return raw


async def _consume(
    factory: async_sessionmaker[AsyncSession], raw: str, purpose: TokenPurpose
) -> tokens.UsableToken | None:
    async with factory() as session:
        used = await tokens.consume(session, raw, purpose)
        await session.commit()
    return used


async def test_a_token_is_used_once(
    factory: async_sessionmaker[AsyncSession], user_id: int
) -> None:
    raw = await _mint(factory, user_id, TokenPurpose.RESET_PASSWORD)

    first = await _consume(factory, raw, TokenPurpose.RESET_PASSWORD)
    second = await _consume(factory, raw, TokenPurpose.RESET_PASSWORD)

    assert first is not None and first.user_id == user_id and first.email == "a@example.com"
    assert second is None


async def test_an_expired_token_is_not_used(
    factory: async_sessionmaker[AsyncSession], user_id: int
) -> None:
    raw = await _mint(factory, user_id, TokenPurpose.VERIFY_EMAIL)
    async with factory() as session:
        await session.execute(
            update(AccountToken)
            .where(AccountToken.token_hash == sha256_hex(raw))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()

    assert await _consume(factory, raw, TokenPurpose.VERIFY_EMAIL) is None
    async with factory() as session:
        assert await tokens.peek(session, raw, TokenPurpose.VERIFY_EMAIL) is None


async def test_a_token_works_only_for_its_purpose(
    factory: async_sessionmaker[AsyncSession], user_id: int
) -> None:
    raw = await _mint(factory, user_id, TokenPurpose.VERIFY_EMAIL)

    assert await _consume(factory, raw, TokenPurpose.RESET_PASSWORD) is None
    assert await _consume(factory, raw, TokenPurpose.VERIFY_EMAIL) is not None


async def test_peek_uses_nothing(factory: async_sessionmaker[AsyncSession], user_id: int) -> None:
    raw = await _mint(factory, user_id, TokenPurpose.RESET_PASSWORD)
    async with factory() as session:
        assert await tokens.peek(session, raw, TokenPurpose.RESET_PASSWORD) is not None
        assert await tokens.peek(session, raw, TokenPurpose.RESET_PASSWORD) is not None
    assert await _consume(factory, raw, TokenPurpose.RESET_PASSWORD) is not None


async def test_using_one_token_closes_the_others(
    factory: async_sessionmaker[AsyncSession], user_id: int
) -> None:
    first = await _mint(factory, user_id, TokenPurpose.RESET_PASSWORD)
    second = await _mint(factory, user_id, TokenPurpose.RESET_PASSWORD)
    verification = await _mint(factory, user_id, TokenPurpose.VERIFY_EMAIL)

    assert await _consume(factory, second, TokenPurpose.RESET_PASSWORD) is not None
    assert await _consume(factory, first, TokenPurpose.RESET_PASSWORD) is None
    assert await _consume(factory, verification, TokenPurpose.VERIFY_EMAIL) is not None


async def test_only_the_digest_is_stored(
    factory: async_sessionmaker[AsyncSession], user_id: int
) -> None:
    raw = await _mint(factory, user_id, TokenPurpose.RESET_PASSWORD)
    async with factory() as session:
        stored = (
            await session.execute(
                select(AccountToken.token_hash).where(AccountToken.user_id == user_id)
            )
        ).scalar_one()
    assert stored == sha256_hex(raw)
    assert raw not in stored
    assert len(raw) >= 43  # 256 bits, base64url


@pytest.mark.parametrize("raw", ["", "x" * (tokens.MAX_TOKEN_LENGTH + 1)])
async def test_an_empty_or_overlong_token_is_refused_without_a_query(
    factory: async_sessionmaker[AsyncSession], raw: str
) -> None:
    async with factory() as session:
        assert await tokens.peek(session, raw, TokenPurpose.RESET_PASSWORD) is None
        assert await tokens.consume(session, raw, TokenPurpose.RESET_PASSWORD) is None


async def test_two_uses_at_once_succeed_once(
    factory: async_sessionmaker[AsyncSession], user_id: int
) -> None:
    """Both transactions run the conditional UPDATE; the row lock makes the second
    see the first's ``used_at`` and match nothing."""
    raw = await _mint(factory, user_id, TokenPurpose.RESET_PASSWORD)
    start = asyncio.Event()

    async def use() -> bool:
        async with factory() as session:
            await start.wait()
            used = await tokens.consume(session, raw, TokenPurpose.RESET_PASSWORD)
            await asyncio.sleep(0.2)  # hold the transaction open past the other's UPDATE
            await session.commit()
            return used is not None

    racers = [asyncio.create_task(use()) for _ in range(2)]
    await asyncio.sleep(0.1)
    start.set()
    assert sorted(await asyncio.gather(*racers)) == [False, True]


@pytest.mark.parametrize(
    ("purpose", "hours"), [(TokenPurpose.VERIFY_EMAIL, 24), (TokenPurpose.RESET_PASSWORD, 1)]
)
async def test_a_token_lives_as_long_as_its_purpose_says(
    factory: async_sessionmaker[AsyncSession], user_id: int, purpose: TokenPurpose, hours: int
) -> None:
    before = datetime.now(UTC)
    await _mint(factory, user_id, purpose)
    after = datetime.now(UTC)
    async with factory() as session:
        expires = (
            await session.execute(
                select(AccountToken.expires_at).where(AccountToken.user_id == user_id)
            )
        ).scalar_one()
    assert before + timedelta(hours=hours) <= expires <= after + timedelta(hours=hours)


async def test_the_table_refuses_an_unknown_purpose(
    factory: async_sessionmaker[AsyncSession], user_id: int
) -> None:
    async with factory() as session:
        session.add(
            AccountToken(
                user_id=user_id,
                purpose="sign_in",
                token_hash="0" * 64,
                email="a@example.com",
                expires_at=datetime.now(UTC),
            )
        )
        with pytest.raises(IntegrityError, match="ck_account_tokens_purpose"):
            await session.flush()


async def test_two_links_of_one_account_used_at_once_give_one_use_and_no_deadlock(
    factory: async_sessionmaker[AsyncSession], user_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each use closes the account's other links. Two at once must not each lock
    their own token and then wait on the other's: one wins, the other finds its
    link closed. The pause before closing gives the second the chance to cross."""
    first = await _mint(factory, user_id, TokenPurpose.VERIFY_EMAIL)
    second = await _mint(factory, user_id, TokenPurpose.VERIFY_EMAIL)
    arrived = 0
    both = asyncio.Event()
    close_open = tokens.close_open

    async def crossing(session: AsyncSession, uid: int, purpose: TokenPurpose) -> None:
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            both.set()
        with contextlib.suppress(TimeoutError):  # the other waits on a lock, as it should
            await asyncio.wait_for(both.wait(), timeout=1.0)
        await close_open(session, uid, purpose)

    monkeypatch.setattr(tokens, "close_open", crossing)

    results = await asyncio.wait_for(
        asyncio.gather(
            _consume(factory, first, TokenPurpose.VERIFY_EMAIL),
            _consume(factory, second, TokenPurpose.VERIFY_EMAIL),
            return_exceptions=True,
        ),
        timeout=30,
    )

    assert not [r for r in results if isinstance(r, BaseException)], results
    assert sorted(r is None for r in results) == [False, True]
