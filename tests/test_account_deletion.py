"""Deleting your own account: ``DELETE /api/auth/me`` (docs/api.md §1.9.7, docs/admin.md §1.1.5).

The acceptance criteria this proves: the last owner of a household that has
other members is refused, and so is the last active operator; otherwise the
account goes with its sessions, tokens, Ask conversations, saved views and
memberships everywhere, each household where it was the only member is
marked for erasure, and in the households that remain its documents and
comments stay, with no author.
"""

import pytest

from library.auth.deps import CSRF_COOKIE, SESSION_COOKIE
from library.models import HouseholdRole
from tests.conftest import OpenClient, create_user, fetch_all
from tests.test_households_api import _household_with
from tests.test_tenancy_context import execute, make_token

pytestmark = [pytest.mark.integration]


def _exists(url: str, user_id: int) -> bool:
    return bool(fetch_all(url, "SELECT id FROM users WHERE id = :u", u=user_id))


def test_a_wrong_password_or_no_body_deletes_nothing(
    client_for: OpenClient, api_database_url: str
) -> None:
    user = create_user(api_database_url)
    client = client_for(user)

    assert client.request("DELETE", "/api/auth/me").status_code == 422
    assert (
        client.request(
            "DELETE", "/api/auth/me", json={"password": user.password, "x": 1}
        ).status_code
        == 422
    )
    wrong = client.request("DELETE", "/api/auth/me", json={"password": "not it"})

    assert wrong.status_code == 403, wrong.text
    assert wrong.json()["detail"] == "That is not your password, so your account was not deleted."
    assert _exists(api_database_url, user.id)


def test_the_last_owner_of_a_household_with_other_members_is_refused(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    owner, member = create_user(api_database_url), create_user(api_database_url)
    household_id = _household_with(
        api_database_url, {owner: HouseholdRole.OWNER, member: HouseholdRole.MEMBER}
    )
    cleanup_households.append(household_id)
    [(name,)] = fetch_all(
        api_database_url, "SELECT name FROM households WHERE id = :h", h=household_id
    )

    refused = client_for(owner).request("DELETE", "/api/auth/me", json={"password": owner.password})

    assert refused.status_code == 409, refused.text
    assert str(name) in refused.json()["detail"]
    assert "owner" in refused.json()["detail"]
    assert _exists(api_database_url, owner.id)
    assert fetch_all(
        api_database_url, "SELECT erasing_at FROM households WHERE id = :h", h=household_id
    ) == [(None,)]

    # With a second owner, the first may go.
    execute(
        api_database_url,
        "UPDATE household_memberships SET role = 'owner' WHERE household_id = :h AND user_id = :u",
        h=household_id,
        u=member.id,
    )
    deleted = client_for(owner).request("DELETE", "/api/auth/me", json={"password": owner.password})
    assert deleted.status_code == 204, deleted.text
    assert not _exists(api_database_url, owner.id)


def test_the_last_active_operator_is_refused(client_for: OpenClient, api_database_url: str) -> None:
    execute(api_database_url, "UPDATE users SET is_admin = false WHERE is_admin")
    operator = create_user(api_database_url, is_admin=True)

    refused = client_for(operator).request(
        "DELETE", "/api/auth/me", json={"password": operator.password}
    )

    assert refused.status_code == 409, refused.text
    assert "operator" in refused.json()["detail"]
    assert _exists(api_database_url, operator.id)
    create_user(api_database_url, is_admin=True)
    deleted = client_for(operator).request(
        "DELETE", "/api/auth/me", json={"password": operator.password}
    )
    assert deleted.status_code == 204, deleted.text


def test_deleting_an_account_erases_its_own_households_and_leaves_the_rest_authorless(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    user = create_user(api_database_url)  # a member of household 1 too
    other = create_user(api_database_url)
    alone = _household_with(api_database_url, {user: HouseholdRole.OWNER})
    shared = _household_with(
        api_database_url, {other: HouseholdRole.OWNER, user: HouseholdRole.MEMBER}
    )
    cleanup_households.extend([alone, shared])
    [(document_id,)] = execute(
        api_database_url,
        "INSERT INTO documents (household_id, sha256, mime_type, source, status, uploader_id) "
        "VALUES (:h, :sha, 'text/plain', 'upload', 'indexed', :u) RETURNING id",
        h=shared,
        sha="ab" * 32,
        u=user.id,
    )
    [(comment_id,)] = execute(
        api_database_url,
        "INSERT INTO document_comments (household_id, document_id, author_id, body) "
        "VALUES (:h, :d, :u, 'Kept for the household') RETURNING id",
        h=shared,
        d=document_id,
        u=user.id,
    )
    for household_id in (shared, 1):
        execute(
            api_database_url,
            "INSERT INTO ask_threads (household_id, user_id, title) VALUES (:h, :u, 'Mine')",
            h=household_id,
            u=user.id,
        )
        execute(
            api_database_url,
            "INSERT INTO saved_views (household_id, user_id, name) VALUES (:h, :u, 'Mine')",
            h=household_id,
            u=user.id,
        )
    [(others_thread,)] = execute(
        api_database_url,
        "INSERT INTO ask_threads (household_id, user_id, title) VALUES (:h, :u, 'Theirs') "
        "RETURNING id",
        h=shared,
        u=other.id,
    )
    make_token(api_database_url, user, shared)
    client = client_for(user)

    deleted = client.request("DELETE", "/api/auth/me", json={"password": user.password})

    assert deleted.status_code == 204, deleted.text
    cookies = deleted.headers.get_list("set-cookie")
    assert any(c.startswith(f"{SESSION_COOKIE}=") and "Max-Age=0" in c for c in cookies)
    assert any(c.startswith(f"{CSRF_COOKIE}=") and "Max-Age=0" in c for c in cookies)
    assert not _exists(api_database_url, user.id)
    for table in ("household_memberships", "sessions", "api_tokens", "ask_threads", "saved_views"):
        rows = fetch_all(
            api_database_url, f"SELECT count(*) FROM {table} WHERE user_id = :u", u=user.id
        )
        assert rows == [(0,)], table
    # The household they were alone in is being erased; the others are not.
    marked = fetch_all(
        api_database_url,
        "SELECT id FROM households WHERE erasing_at IS NOT NULL AND id = ANY(:ids)",
        ids=[alone, shared, 1],
    )
    assert marked == [(alone,)]
    queued = fetch_all(
        api_database_url,
        "SELECT args FROM procrastinate_jobs WHERE task_name = 'library.jobs.erase_household'",
    )
    assert queued == [({"household_id": alone},)]
    # What they wrote in the shared household stays, with no author.
    assert fetch_all(
        api_database_url, "SELECT uploader_id FROM documents WHERE id = :d", d=document_id
    ) == [(None,)]
    assert fetch_all(
        api_database_url, "SELECT author_id FROM document_comments WHERE id = :c", c=comment_id
    ) == [(None,)]
    assert fetch_all(
        api_database_url, "SELECT id FROM ask_threads WHERE id = :t", t=others_thread
    ) == [(others_thread,)]
    # Signed out: the session is gone.
    assert client.get("/api/auth/me").status_code == 401
