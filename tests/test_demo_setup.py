"""``library demo setup``, ``seed`` and ``remove`` (``library.demo.setup``, docs/admin.md §1.1.8).

The acceptance criteria this proves (plan W4, second half):

- setup makes exactly one demo household, "Demo library", with no Ask on
  the subscription, a daily AI cap of $2.00 and a monthly one of $62.00;
  its one member is an inactive owner that is not a demo account and has
  no email or usable password; the operator is not a member; it holds the
  seeded archive, and no AI spend;
- a second setup is refused, saying what to do, and changes nothing;
- ``demo seed`` refuses a demo household that is not empty and seeds one
  that is; ``demo remove`` takes the exact name, deletes the demo accounts
  and the owner and marks the household for erasure.

The CLI runs on the API test database as a deployment has it (app role and
system role), with the model clients booby-trapped
(``tests.test_demo_seed.no_model_calls``) and an in-memory job queue.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from procrastinate.testing import InMemoryConnector
from typer.testing import CliRunner

from library.auth.passwords import verify_password
from library.cli import app as cli_app
from library.config import get_settings
from library.demo import content
from library.demo.setup import DAILY_AI_CAP_USD, MONTHLY_AI_CAP_USD
from library.jobs import job_app
from library.models import HouseholdRole
from tests.conftest import create_user, fetch_all
from tests.test_demo_seed import no_model_calls  # noqa: F401  (a fixture)
from tests.test_tenancy_context import execute

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_model_calls")]

runner = CliRunner()

#: The one line a setup prints, the household's id aside.
SET_UP = re.compile(
    r"^Demo library set up: household (\d+), 24 documents, 2 notes, 2 charts\. "
    r"Thumbnails and embeddings are queued\.$",
    re.MULTILINE,
)


@pytest.fixture
def demo_cli(
    created_households: None,
    app_database_url: str,
    system_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[InMemoryConnector]:
    """The CLI as the worker container runs it; the demo household is deleted after.

    Asks for ``created_households`` itself, so the household a test sets up
    never outlives it (``uq_households_one_demo``).
    """
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        yield connector
    get_settings.cache_clear()


def _setup() -> int:
    result = runner.invoke(cli_app, ["demo", "setup"])
    assert result.exit_code == 0, result.output
    found = SET_UP.search(result.output)
    assert found, result.output
    return int(found.group(1))


def _demo_households(url: str) -> list[tuple[object, ...]]:
    return fetch_all(
        url,
        "SELECT id, name, allow_subscription, daily_ai_cap_usd, monthly_ai_cap_usd, erasing_at "
        "FROM households WHERE is_demo ORDER BY id",
    )


def _members(url: str, household_id: int) -> list[tuple[object, ...]]:
    return fetch_all(
        url,
        "SELECT u.username, u.display_name, m.role, u.is_active, u.is_demo, u.is_admin, u.email "
        "FROM household_memberships m JOIN users u ON u.id = m.user_id "
        "WHERE m.household_id = :h ORDER BY u.id",
        h=household_id,
    )


def _count(url: str, table: str, household_id: int) -> int:
    [(n,)] = fetch_all(url, f"SELECT count(*) FROM {table} WHERE household_id = :h", h=household_id)
    return int(str(n))


def test_setup_makes_one_demo_household_with_its_caps_and_a_non_login_owner(
    demo_cli: InMemoryConnector, api_database_url: str
) -> None:
    operator = create_user(api_database_url, is_admin=True)

    household_id = _setup()

    assert _demo_households(api_database_url) == [
        (household_id, "Demo library", False, DAILY_AI_CAP_USD, MONTHLY_AI_CAP_USD, None)
    ]
    assert str(DAILY_AI_CAP_USD) == "2.00" and str(MONTHLY_AI_CAP_USD) == "62.00"
    # One member: the owner, who cannot sign in and is not a demo account.
    assert _members(api_database_url, household_id) == [
        ("demo-owner", "Demo owner", HouseholdRole.OWNER.value, False, False, False, None)
    ]
    [(password_hash,)] = fetch_all(
        api_database_url, "SELECT password_hash FROM users WHERE username = 'demo-owner'"
    )
    assert not verify_password("", str(password_hash))
    # The operator is no member of it (plan D3).
    assert (
        fetch_all(
            api_database_url,
            "SELECT 1 FROM household_memberships WHERE household_id = :h AND user_id = :u",
            h=household_id,
            u=operator.id,
        )
        == []
    )
    total = len(content.DOCUMENTS) + len(content.NOTES)
    assert _count(api_database_url, "documents", household_id) == total == 26
    assert _count(api_database_url, "charts", household_id) == 2
    assert _count(api_database_url, "llm_spend", household_id) == 0
    tasks = sorted(job["task_name"] for job in demo_cli.jobs.values())
    assert tasks.count("library.jobs.embed_document") == total
    assert tasks.count("library.jobs.generate_thumbnail") == len(content.DOCUMENTS)


def test_a_second_setup_is_refused_and_changes_nothing(
    demo_cli: InMemoryConnector, api_database_url: str
) -> None:
    household_id = _setup()
    before = _count(api_database_url, "documents", household_id)

    result = runner.invoke(cli_app, ["demo", "setup"])

    assert result.exit_code == 1
    assert result.output.strip() == (
        f"error: there is a demo household already (household {household_id}, 'Demo library'), "
        "so nothing was set up. To start it clean, run `library demo reset`."
    )
    assert [row[0] for row in _demo_households(api_database_url)] == [household_id]
    assert fetch_all(
        api_database_url, "SELECT count(*) FROM users WHERE username = 'demo-owner'"
    ) == [(1,)]
    assert _count(api_database_url, "documents", household_id) == before


def test_setup_refuses_when_the_owners_name_is_taken(
    demo_cli: InMemoryConnector, api_database_url: str
) -> None:
    create_user(api_database_url, "demo-owner")

    result = runner.invoke(cli_app, ["demo", "setup"])

    assert result.exit_code == 1
    assert "a user named 'demo-owner' exists already" in result.output
    assert "Rename or delete that user first." in result.output
    assert _demo_households(api_database_url) == []


def test_demo_seed_refuses_a_full_demo_household_and_seeds_an_empty_one(
    demo_cli: InMemoryConnector, api_database_url: str
) -> None:
    nothing = runner.invoke(cli_app, ["demo", "seed"])
    assert nothing.exit_code == 1
    assert "there is no demo household, so nothing was seeded." in nothing.output

    household_id = _setup()
    full = runner.invoke(cli_app, ["demo", "seed"])
    assert full.exit_code == 1
    assert full.output.strip() == (
        f"error: the demo household (household {household_id}) already holds 26 documents and "
        "2 charts, so nothing was seeded. Run `library demo reset` to start it clean."
    )

    emptied = runner.invoke(
        cli_app,
        ["household", "reset", "--household", str(household_id), "--confirm", "Demo library"],
    )
    assert emptied.exit_code == 0, emptied.output
    assert _count(api_database_url, "documents", household_id) == 0

    seeded = runner.invoke(cli_app, ["demo", "seed"])

    assert seeded.exit_code == 0, seeded.output
    assert seeded.output.strip() == (
        f"Demo library seeded: household {household_id}, 24 documents, 2 notes, 2 charts. "
        "Thumbnails and embeddings are queued."
    )
    assert _count(api_database_url, "documents", household_id) == 26


def test_demo_remove_deletes_the_accounts_and_marks_the_household_for_erasure(
    demo_cli: InMemoryConnector, api_database_url: str
) -> None:
    household_id = _setup()
    visitor = create_user(api_database_url, household_id=household_id, role=HouseholdRole.VIEWER)
    execute(api_database_url, "UPDATE users SET is_demo = true WHERE id = :u", u=visitor.id)

    wrong = runner.invoke(cli_app, ["demo", "remove", "--confirm", "Demo"])
    assert wrong.exit_code == 1
    assert "does not match the demo household's name, 'Demo library'" in wrong.output
    assert _demo_households(api_database_url)[0][5] is None

    result = runner.invoke(cli_app, ["demo", "remove", "--confirm", "Demo library"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == (
        f"Demo library (household {household_id}) is being erased: deleted 1 demo account and "
        "the demo owner. The erasure job removes its documents and files."
    )
    assert _demo_households(api_database_url)[0][5] is not None
    assert fetch_all(
        api_database_url,
        "SELECT count(*) FROM users WHERE is_demo OR username = 'demo-owner'",
    ) == [(0,)]
    erasures = [
        job["args"]
        for job in demo_cli.jobs.values()
        if job["task_name"] == "library.jobs.erase_household"
    ]
    assert erasures == [{"household_id": household_id}]

    again = runner.invoke(cli_app, ["demo", "setup"])
    assert again.exit_code == 1
    assert "is still being erased, so no new one was set up" in again.output


def test_demo_reset_by_hand_says_what_it_did(
    demo_cli: InMemoryConnector, api_database_url: str
) -> None:
    nothing = runner.invoke(cli_app, ["demo", "reset"])
    assert nothing.exit_code == 1
    assert nothing.output.strip() == (
        "error: there is no demo household, so nothing was reset. Run `library demo setup` to "
        "make one."
    )

    household_id = _setup()
    for _ in range(2):
        visitor = create_user(
            api_database_url, household_id=household_id, role=HouseholdRole.VIEWER
        )
        execute(api_database_url, "UPDATE users SET is_demo = true WHERE id = :u", u=visitor.id)

    result = runner.invoke(cli_app, ["demo", "reset"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == (
        f"Demo library reset: deleted 2 demo accounts and 26 documents; seeded household "
        f"{household_id}, 24 documents, 2 notes, 2 charts. Thumbnails and embeddings are queued."
    )
    assert fetch_all(api_database_url, "SELECT count(*) FROM users WHERE is_demo") == [(0,)]
    assert _count(api_database_url, "documents", household_id) == 26
