"""``library user set-email``: give an account its email (docs/accounts.md §1.1).

Registered on the ``user`` command group by ``library.cli``. It imports that
module's helpers when it runs, so the two modules do not import each other
at load time.
"""

import asyncio

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from library.accounts import service
from library.accounts.models import TokenPurpose
from library.accounts.tasks import queue_mail_to_user


def user_set_email(
    username: str,
    email: str,
    verified: bool = typer.Option(
        False,
        "--verified",
        help="Mark the address verified now, without a mail. Only for an address you know "
        "is theirs.",
    ),
) -> None:
    """Give a user an email address. Without --verified, a verification mail goes to it.

    Until the address is verified it signs no one in, gets no reset mail and
    accepts no invite.
    """
    from library.cli import _get_user, _run_system
    from library.jobs import job_app

    async def operation(session: AsyncSession) -> tuple[int, str]:
        user = await _get_user(session, username)
        try:
            normalised = await service.set_email(session, user, email, verified=verified)
        except ValueError as error:
            typer.echo(f"error: {error}")
            raise typer.Exit(code=1) from None
        except service.EmailTakenError as error:
            typer.echo(f"error: {error}")
            raise typer.Exit(code=1) from None
        await session.commit()
        return user.id, normalised

    user_id, normalised = _run_system(operation)
    if verified:
        typer.echo(f"{username} now has the verified email {normalised}")
        return

    async def queue() -> None:
        async with job_app.open_async():
            await queue_mail_to_user(user_id, TokenPurpose.VERIFY_EMAIL)

    asyncio.run(queue())
    typer.echo(f"{username} now has the email {normalised}; a verification mail is queued")
