"""Reading a mailed-in message's plus-address (library.email_routing).

Only the token picks a household; the receiving server's headers decide before
the sender's; two tokens are ambiguous; ``From:`` is never read.
"""

from email.message import EmailMessage

import pytest

from library.email_routing import (
    TOKEN_LENGTH,
    Dropbox,
    Rejection,
    addressed_tag,
    new_token,
    token_hash,
)

DROPBOX = Dropbox.parse("Dropbox@Example.com")
TOKEN_A: str = "a" * TOKEN_LENGTH
TOKEN_B: str = "b" * TOKEN_LENGTH


def _message(**headers: str | list[str]) -> EmailMessage:
    message = EmailMessage()
    for name, value in headers.items():
        for item in value if isinstance(value, list) else [value]:
            message[name.replace("_", "-")] = item
    return message


def test_a_token_is_128_random_bits_in_26_characters() -> None:
    tokens = {new_token() for _ in range(50)}
    assert len(tokens) == 50
    assert all(len(t) == TOKEN_LENGTH and t == t.lower() and t.isalnum() for t in tokens)


def test_the_hash_ignores_case_and_is_not_the_token() -> None:
    token = new_token()
    assert token_hash(token) == token_hash(token.upper())
    assert token not in token_hash(token)


@pytest.mark.parametrize("address", ["", "nobody", "a+b@example.com", "@example.com"])
def test_the_dropbox_is_a_plain_address(address: str) -> None:
    with pytest.raises(ValueError, match="LIBRARY_EMAIL_ADDRESS"):
        Dropbox.parse(address)


def test_the_household_address_is_the_dropbox_with_its_token() -> None:
    assert DROPBOX.address_for(TOKEN_A) == f"dropbox+{TOKEN_A}@example.com"


def test_delivered_to_wins_over_to() -> None:
    message = _message(
        Delivered_To=f"dropbox+{TOKEN_A}@example.com",
        To=f"Someone <dropbox+{TOKEN_B}@example.com>",
    )
    routed = addressed_tag(message, DROPBOX)
    assert (routed.tag, routed.rejection, routed.header) == (TOKEN_A, None, "Delivered-To")


def test_x_original_to_comes_before_to() -> None:
    message = _message(
        X_Original_To=f"dropbox+{TOKEN_A}@example.com", To=f"dropbox+{TOKEN_B}@example.com"
    )
    assert addressed_tag(message, DROPBOX).tag == TOKEN_A


def test_to_and_cc_are_read_last() -> None:
    message = _message(To="someone@example.org", Cc=f"DROPBOX+{TOKEN_B.upper()}@EXAMPLE.COM")
    assert addressed_tag(message, DROPBOX).tag == TOKEN_B


def test_a_delivered_to_elsewhere_is_passed_over() -> None:
    """A forwarding mailbox adds its own Delivered-To; only the dropbox's counts."""
    message = _message(
        Delivered_To=["member@example.org", f"dropbox+{TOKEN_A}@example.com"],
        To="member@example.org",
    )
    assert addressed_tag(message, DROPBOX).tag == TOKEN_A


def test_from_never_picks_a_household() -> None:
    message = _message(From=f"dropbox+{TOKEN_A}@example.com", To="someone@example.org")
    routed = addressed_tag(message, DROPBOX)
    assert (routed.tag, routed.rejection) == (None, Rejection.NOT_ADDRESSED)


def test_two_tokens_are_ambiguous() -> None:
    message = _message(
        Delivered_To=[f"dropbox+{TOKEN_A}@example.com", f"dropbox+{TOKEN_B}@example.com"]
    )
    routed = addressed_tag(message, DROPBOX)
    assert (routed.tag, routed.rejection) == (None, Rejection.AMBIGUOUS)


def test_the_same_token_twice_is_not_ambiguous() -> None:
    message = _message(To=f"dropbox+{TOKEN_A}@example.com", Cc=f"dropbox+{TOKEN_A}@example.com")
    assert addressed_tag(message, DROPBOX).tag == TOKEN_A


def test_the_bare_dropbox_has_no_token() -> None:
    routed = addressed_tag(_message(Delivered_To="dropbox@example.com"), DROPBOX)
    assert (routed.tag, routed.rejection) == (None, Rejection.NO_TOKEN)


def test_the_bare_address_beside_a_token_is_ambiguous() -> None:
    """In one header the two disagree, so it is rejected rather than guessed."""
    message = _message(To=f"dropbox@example.com, dropbox+{TOKEN_A}@example.com")
    assert addressed_tag(message, DROPBOX).rejection is Rejection.AMBIGUOUS


def test_a_bare_delivered_to_falls_through_to_x_original_to() -> None:
    """Some servers write the address with its +tag stripped into Delivered-To."""
    message = _message(
        Delivered_To="dropbox@example.com",
        X_Original_To=f"dropbox+{TOKEN_A}@example.com",
        To=f"dropbox+{TOKEN_B}@example.com",
    )
    routed = addressed_tag(message, DROPBOX)
    assert (routed.tag, routed.rejection, routed.header) == (TOKEN_A, None, "X-Original-To")


def test_bare_server_headers_fall_through_to_to() -> None:
    message = _message(
        Delivered_To="dropbox@example.com",
        X_Original_To="dropbox@example.com",
        To=f"dropbox+{TOKEN_B}@example.com",
    )
    routed = addressed_tag(message, DROPBOX)
    assert (routed.tag, routed.rejection, routed.header) == (TOKEN_B, None, "To+Cc")


def test_bare_everywhere_has_no_token_and_names_the_first_header() -> None:
    message = _message(Delivered_To="dropbox@example.com", To="Library <dropbox@example.com>")
    routed = addressed_tag(message, DROPBOX)
    assert (routed.tag, routed.rejection, routed.header) == (
        None,
        Rejection.NO_TOKEN,
        "Delivered-To",
    )


def test_a_bare_delivered_to_then_two_tokens_is_ambiguous() -> None:
    message = _message(
        Delivered_To="dropbox@example.com",
        To=f"dropbox+{TOKEN_A}@example.com",
        Cc=f"dropbox+{TOKEN_B}@example.com",
    )
    assert addressed_tag(message, DROPBOX).rejection is Rejection.AMBIGUOUS


@pytest.mark.parametrize(
    "address",
    [
        f"other+{TOKEN_A}@example.com",
        f"dropbox+{TOKEN_A}@example.org",
        f"xdropbox+{TOKEN_A}@example.com",
        f"dropbox+{TOKEN_A}@sub.example.com",
    ],
)
def test_a_lookalike_address_is_not_the_dropbox(address: str) -> None:
    assert addressed_tag(_message(To=address), DROPBOX).rejection is Rejection.NOT_ADDRESSED
