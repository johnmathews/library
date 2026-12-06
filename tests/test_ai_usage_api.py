"""The AI spend routes, and the 429 Ask and chart drafting answer over the cap.

``GET /api/household/ai-usage`` (a member or above), the operator's ``GET
/api/admin/ai-usage`` and ``PATCH /api/admin/households/{id}/ai-cap``
(docs/api.md §1.26.6), and ``household_ai_budget_exhausted`` (§1.11). Each test
works in a bare household of its own, so a cap it sets touches no other test.
"""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from library.llm import metering
from library.models import HouseholdRole
from tests.conftest import OpenClient, create_user, fetch_all
from tests.test_tenancy_context import execute

pytestmark = pytest.mark.integration

MODEL = "claude-haiku-4-5"


def _household(url: str, cleanup: list[int], *, cap: str | None = None) -> int:
    [(household_id,)] = execute(
        url,
        "INSERT INTO households (name, monthly_ai_cap_usd) "
        "VALUES (:n, CAST(:cap AS numeric)) RETURNING id",
        n=f"Usage {uuid.uuid4().hex[:8]}",
        cap=cap,
    )
    cleanup.append(int(household_id))
    return int(household_id)


def _spend(url: str, household_id: int | None, surface: str, usd: str, status: str) -> None:
    column = "cost_usd" if status == "settled" else "reserved_usd"
    execute(
        url,
        f"INSERT INTO llm_spend (household_id, surface, model, backend, status, {column}) "
        "VALUES (:h, :s, :m, 'api', :st, CAST(:usd AS numeric))",
        h=household_id,
        s=surface,
        m=MODEL,
        st=status,
        usd=usd,
    )


def _member_client(
    client_for: OpenClient, url: str, household_id: int, role: HouseholdRole
) -> TestClient:
    return client_for(create_user(url, household_id=household_id, role=role))


# ------------------------------------------------------ the household's month


def test_a_member_sees_the_households_month_by_surface(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households, cap="2.00")
    _spend(api_database_url, household, "extraction", "0.5", "settled")
    _spend(api_database_url, household, "extraction", "0.25", "settled")
    _spend(api_database_url, household, "ask", "0.1", "reserved")
    _spend(api_database_url, household, "markdown", "0.3", "released")
    # Last month's does not count.
    execute(
        api_database_url,
        "INSERT INTO llm_spend (household_id, surface, model, backend, status, cost_usd, "
        "created_at) VALUES (:h, 'ask', :m, 'api', 'settled', 9, now() - interval '40 days')",
        h=household,
        m=MODEL,
    )
    client = _member_client(client_for, api_database_url, household, HouseholdRole.MEMBER)

    response = client.get("/api/household/ai-usage")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["month"] == metering.month_start().strftime("%Y-%m")
    assert body == {
        "household_id": household,
        "month": body["month"],
        "cap_usd": 2.0,
        "cap_is_default": False,
        "settled_usd": 0.75,
        "reserved_usd": 0.1,
        "remaining_usd": 1.15,
        "by_surface": [
            {"surface": "ask", "calls": 1, "settled_usd": 0.0, "reserved_usd": 0.1},
            {"surface": "extraction", "calls": 2, "settled_usd": 0.75, "reserved_usd": 0.0},
        ],
    }


def test_the_remaining_budget_is_never_below_zero_and_the_default_cap_is_named(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households)
    _spend(api_database_url, household, "ask", "99", "settled")
    client = _member_client(client_for, api_database_url, household, HouseholdRole.OWNER)

    body = client.get("/api/household/ai-usage").json()

    assert body["cap_is_default"] is True
    assert body["remaining_usd"] == 0.0


def test_a_viewer_does_not_see_the_households_spend(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households)
    client = _member_client(client_for, api_database_url, household, HouseholdRole.VIEWER)

    assert client.get("/api/household/ai-usage").status_code == 403


# ------------------------------------------------------------- the operator


def test_the_operator_sees_every_household_and_the_eval_spend(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    capped = _household(api_database_url, cleanup_households, cap="10.00")
    _spend(api_database_url, capped, "markdown", "1.5", "settled")
    _spend(api_database_url, None, "eval", "0.4", "settled")
    # An erased household's spend this month stays listed, with no name.
    erased = 900_000 + int(uuid.uuid4().int % 99_999)
    _spend(api_database_url, erased, "ask", "0.2", "settled")
    operator = client_for(create_user(api_database_url, is_admin=True))

    response = operator.get("/api/admin/ai-usage")

    assert response.status_code == 200, response.text
    body = response.json()
    by_id = {entry["household_id"]: entry for entry in body["households"]}
    assert by_id[capped] == {
        "household_id": capped,
        "name": by_id[capped]["name"],
        "cap_usd": 10.0,
        "cap_is_default": False,
        "settled_usd": 1.5,
        "reserved_usd": 0.0,
        "remaining_usd": 8.5,
    }
    assert by_id[capped]["name"].startswith("Usage ")
    assert by_id[erased]["name"] is None
    assert by_id[erased]["settled_usd"] == 0.2
    assert 1 in by_id
    assert body["eval_usd"] >= 0.4
    assert body["default_cap_usd"] == 5.0
    execute(api_database_url, "DELETE FROM llm_spend WHERE household_id = :h", h=erased)


def test_the_operator_sets_and_clears_a_households_cap(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households)
    operator = client_for(create_user(api_database_url, is_admin=True))
    path = f"/api/admin/households/{household}/ai-cap"

    raised = operator.patch(path, json={"monthly_ai_cap_usd": 25})
    assert raised.status_code == 200, raised.text
    assert (raised.json()["cap_usd"], raised.json()["cap_is_default"]) == (25.0, False)
    assert fetch_all(
        api_database_url,
        "SELECT CAST(monthly_ai_cap_usd AS text) FROM households WHERE id = :h",
        h=household,
    ) == [("25.00",)]

    cleared = operator.patch(path, json={"monthly_ai_cap_usd": None})
    assert (cleared.json()["cap_usd"], cleared.json()["cap_is_default"]) == (5.0, True)

    assert operator.patch(path, json={"monthly_ai_cap_usd": -1}).status_code == 422
    assert operator.patch(path, json={"cap": 3}).status_code == 422
    missing = operator.patch(
        "/api/admin/households/987654321/ai-cap", json={"monthly_ai_cap_usd": 1}
    )
    assert missing.status_code == 404


def test_a_household_owner_may_not_set_a_cap(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households)
    owner = _member_client(client_for, api_database_url, household, HouseholdRole.OWNER)

    response = owner.patch(
        f"/api/admin/households/{household}/ai-cap", json={"monthly_ai_cap_usd": 1000}
    )

    assert response.status_code == 403
    assert owner.get("/api/admin/ai-usage").status_code == 403


# ----------------------------------------------------- 429 over the cap


class _NeverCalled:
    """An Anthropic client that fails the test if any call reaches it."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.messages = SimpleNamespace(create=self._call, parse=self._call)

    async def _call(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        raise AssertionError("the model was called over the household's cap")

    async def __aenter__(self) -> "_NeverCalled":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


@pytest.fixture
def never_called(monkeypatch: pytest.MonkeyPatch) -> _NeverCalled:
    fake = _NeverCalled()
    monkeypatch.setattr(metering, "new_anthropic_client", lambda api_key, **_: fake)
    monkeypatch.setenv("LIBRARY_ANTHROPIC_API_KEY", "test-key")
    return fake


def _assert_budget_exhausted(response: Any) -> None:
    assert response.status_code == 429, response.text
    body = response.json()
    assert body["code"] == "household_ai_budget_exhausted"
    assert "used its AI budget for this month" in body["detail"]
    assert "$1.00" in body["detail"]


def test_ask_over_the_cap_is_a_429_before_any_call_and_saves_nothing(
    client_for: OpenClient,
    api_database_url: str,
    cleanup_households: list[int],
    never_called: _NeverCalled,
) -> None:
    household = _household(api_database_url, cleanup_households, cap="1.00")
    _spend(api_database_url, household, "ask", "1.00", "settled")
    client = _member_client(client_for, api_database_url, household, HouseholdRole.MEMBER)

    response = client.post("/api/ask", json={"question": "what did we pay?"})

    _assert_budget_exhausted(response)
    assert never_called.calls == []
    assert fetch_all(
        api_database_url, "SELECT count(*) FROM ask_threads WHERE household_id = :h", h=household
    ) == [(0,)]


def test_drafting_a_chart_over_the_cap_is_a_429_before_any_call(
    client_for: OpenClient,
    api_database_url: str,
    cleanup_households: list[int],
    never_called: _NeverCalled,
) -> None:
    household = _household(api_database_url, cleanup_households, cap="1.00")
    _spend(api_database_url, household, "chart_draft", "0.999", "settled")
    client = _member_client(client_for, api_database_url, household, HouseholdRole.MEMBER)

    response = client.post(
        "/api/spending/draft", json={"question": "software", "display_currency": "EUR"}
    )

    _assert_budget_exhausted(response)
    assert never_called.calls == []
