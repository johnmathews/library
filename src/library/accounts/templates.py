"""The account mails, in plain text, in Library's voice (brand/design-system/project/voice.md).

Each link carries its token in the fragment (``#token=``), which a browser
never sends to a server, so the token stays out of access logs. The web app
reads it from there (docs/frontend.md).
"""

from datetime import timedelta

from library.accounts.mail import MailMessage

#: Where the web app takes each link.
VERIFY_EMAIL_PATH: str = "/verify-email"
RESET_PASSWORD_PATH: str = "/reset-password"

_FOOTER: str = "\n\n-- \nLibrary\n"


def page(base_url: str | None, path: str) -> str:
    """``{base_url}{path}``; relative when no base URL is set."""
    return f"{base_url.rstrip('/')}{path}" if base_url else path


def link(base_url: str | None, path: str, token: str) -> str:
    """``{base_url}{path}#token={token}``; relative when no base URL is set."""
    return page(base_url, f"{path}#token={token}")


def _hours(ttl: timedelta) -> str:
    hours = round(ttl.total_seconds() / 3600)
    return f"{hours} hour" if hours == 1 else f"{hours} hours"


def verify_email(to: str, url: str, ttl: timedelta) -> MailMessage:
    """The mail that proves the account receives mail at ``to``."""
    return MailMessage(
        to=to,
        subject="Confirm your email address for Library",
        body=(
            "This address was given for a Library account. To confirm it, open this link:\n\n"
            f"{url}\n\n"
            f"The link works once, for {_hours(ttl)}. If the account is not yours, ignore this "
            "mail: nothing changes until the link is opened." + _FOOTER
        ),
        kind="verify-email mail",
    )


#: Where the web app signs people in; the "account exists" mail points there.
LOGIN_PATH: str = "/login"


def account_exists(to: str, login_url: str) -> MailMessage:
    """The mail a signup with an address that already has an account sends instead.

    It carries no link that does anything: the signup created nothing.
    """
    return MailMessage(
        to=to,
        subject="You already have a Library account",
        body=(
            "Someone tried to create a Library account with this address, which already has "
            "one. Nothing was created. To sign in, use this address and its password:\n\n"
            f"{login_url}\n\n"
            'A forgotten password can be reset from there, with "Forgot password". If the '
            "signup was not yours, ignore this mail." + _FOOTER
        ),
        kind="account-exists mail",
    )


def reset_password(to: str, url: str, ttl: timedelta) -> MailMessage:
    """The mail that lets the account's owner choose a new password."""
    return MailMessage(
        to=to,
        subject="Reset your Library password",
        body=(
            "A new password was asked for on the Library account with this address. To choose "
            "one, open this link:\n\n"
            f"{url}\n\n"
            f"The link works once, for {_hours(ttl)}. Choosing a new password signs the "
            "account out everywhere. If the request was not yours, ignore this mail: the "
            "password stays as it is." + _FOOTER
        ),
        kind="reset-password mail",
    )


def invite(to: str, url: str, household_name: str, ttl: timedelta) -> MailMessage:
    """The mail that invites ``to`` into a household."""
    days = round(ttl.total_seconds() / 86400)
    return MailMessage(
        to=to,
        subject=f"An invite to {household_name} on Library",
        body=(
            f"This address is invited to join the household {household_name} on Library. "
            "To accept, open this link and sign in, or create an account with this "
            "address:\n\n"
            f"{url}\n\n"
            f"The invite works for {days} days. If it is not for you, ignore this mail." + _FOOTER
        ),
        kind="invite mail",
    )
