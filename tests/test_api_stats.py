"""``GET /api/stats/documents-over-time``: the HTTP face of ``count_over_time``.

The counting is tested in ``test_structured_query.py``. What only the route can
get wrong is asserted here: the parameters reaching the query, the response
shape the web app's chart is built on, who may call it, and that a bad
parameter is refused rather than ignored.

The API test database is shared across the session, so every document these
tests seed lives in 2031 and every request is windowed to it. Counts are then
exact whatever other tests left behind.
"""

import hashlib
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient

from library.models import DocumentSource, HouseholdRole
from tests.conftest import AuthUser, OpenClient, create_user
from tests.test_tenancy_context import execute

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]

URL = "/api/stats/documents-over-time"
#: A window no other fixture uses.
WINDOW = {"date_from": "2031-01-01", "date_to": "2031-03-31", "date_field": "document_date"}


def _seed(
    database_url: str,
    day: date,
    source: DocumentSource = DocumentSource.UPLOAD,
    household_id: int = 1,
) -> None:
    """One document dated ``day``, made as the owner."""
    execute(
        database_url,
        "INSERT INTO documents (household_id, sha256, mime_type, source, document_date) "
        "VALUES (:h, :s, 'application/pdf', :src, :d)",
        h=household_id,
        s=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
        src=source.value,
        d=day,
    )


def test_a_monthly_series_is_zero_filled(api_client: TestClient, api_database_url: str) -> None:
    _seed(api_database_url, date(2031, 1, 10))
    _seed(api_database_url, date(2031, 1, 20))
    _seed(api_database_url, date(2031, 3, 5))

    response = api_client.get(URL, params=WINDOW)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result_type"] == "count_over_time"
    assert [(r["period"], r["period_start"], r["count"]) for r in body["rows"]] == [
        ("2031-01", "2031-01-01", 2),
        ("2031-02", "2031-02-01", 0),
        ("2031-03", "2031-03-01", 1),
    ]
    assert all("by_source" not in row for row in body["rows"])
    assert body["coverage"]["matched"] == 3
    assert body["coverage"]["included"] == 3
    assert body["timeline"] == {
        "date_field": "document_date",
        "interval": "month",
        "time_zone": "Europe/Amsterdam",
        "first_period": "2031-01",
        "last_period": "2031-03",
        "partial_last_period": False,
    }


def test_interval_and_filters_reach_the_query(
    api_client: TestClient, api_database_url: str
) -> None:
    _seed(api_database_url, date(2031, 1, 6), DocumentSource.EMAIL)
    _seed(api_database_url, date(2031, 1, 7), DocumentSource.UPLOAD)

    response = api_client.get(
        URL,
        params={
            "date_from": "2031-01-06",
            "date_to": "2031-01-08",
            "date_field": "document_date",
            "interval": "day",
            "source": "email",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [(r["period"], r["count"]) for r in body["rows"]] == [
        ("2031-01-06", 1),
        ("2031-01-07", 0),
        ("2031-01-08", 0),
    ]
    assert body["timeline"]["interval"] == "day"


def test_split_by_source_adds_by_source(api_client: TestClient, api_database_url: str) -> None:
    _seed(api_database_url, date(2031, 2, 1), DocumentSource.EMAIL)
    _seed(api_database_url, date(2031, 2, 2), DocumentSource.EMAIL)
    _seed(api_database_url, date(2031, 2, 3), DocumentSource.UPLOAD)

    response = api_client.get(URL, params={**WINDOW, "split": "source"})

    assert response.status_code == 200, response.text
    rows = {row["period"]: row for row in response.json()["rows"]}
    assert rows["2031-02"]["by_source"] == {"email": 2, "upload": 1}
    assert rows["2031-01"]["by_source"] == {}


def test_the_default_series_counts_when_documents_were_added(
    api_client: TestClient, api_database_url: str
) -> None:
    _seed(api_database_url, date(2031, 1, 10))
    execute(
        api_database_url,
        "UPDATE documents SET created_at = '2031-02-10 12:00+01' "
        "WHERE document_date = '2031-01-10'",
    )

    response = api_client.get(URL, params={"date_from": "2031-01-01", "date_to": "2031-03-31"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["timeline"]["date_field"] == "added"
    assert body["timeline"]["interval"] == "month"
    assert {r["period"]: r["count"] for r in body["rows"]} == {
        "2031-01": 0,
        "2031-02": 1,
        "2031-03": 0,
    }


def test_signed_out_is_401(anon_client: TestClient) -> None:
    assert anon_client.get(URL).status_code == 401


@pytest.mark.parametrize(
    "params",
    [
        {"interval": "year"},
        {"date_field": "created"},
        {"split": "kind"},
        {"source": "carrier-pigeon"},
        {"date_from": "not-a-date"},
        {"date_from": "2031-03-01", "date_to": "2031-02-01"},
        {"colour": "blue"},
    ],
)
def test_a_bad_parameter_is_422(api_client: TestClient, params: dict[str, str]) -> None:
    response = api_client.get(URL, params=params)

    assert response.status_code == 422, response.text


def test_another_households_documents_are_not_counted(
    client_for: OpenClient, api_database_url: str, second_household: int
) -> None:
    _seed(api_database_url, date(2031, 1, 10))
    _seed(api_database_url, date(2031, 1, 11), household_id=second_household)
    _seed(api_database_url, date(2031, 1, 12), household_id=second_household)
    mine = client_for(create_user(api_database_url))
    theirs = client_for(create_user(api_database_url, household_id=second_household))

    in_one = mine.get(URL, params=WINDOW).json()
    in_two = theirs.get(URL, params=WINDOW).json()

    assert [r["count"] for r in in_one["rows"]] == [1, 0, 0]
    assert [r["count"] for r in in_two["rows"]] == [2, 0, 0]
    assert in_one["coverage"]["matched"] == 1
    assert in_two["coverage"]["matched"] == 2


def test_a_viewer_may_read_it(client_for: OpenClient, api_database_url: str) -> None:
    _seed(api_database_url, date(2031, 1, 10))
    viewer: AuthUser = create_user(api_database_url, role=HouseholdRole.VIEWER)

    response = client_for(viewer).get(URL, params=WINDOW)

    assert response.status_code == 200, response.text
    assert [r["count"] for r in response.json()["rows"]] == [1, 0, 0]
