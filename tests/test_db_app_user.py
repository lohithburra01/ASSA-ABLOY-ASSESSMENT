"""Ticket 18 (REQUIREMENTS D2 least privilege; AZ "principle of least privilege"): in Azure the app logs in as
its own database user that can read and write rows but cannot change or delete the tables, and cannot delete
claim history. The admin login is used only by the deploy script (schema + seed)."""
import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app import config, db

USER, PASSWORD = "claims_app_test", "Test-pass-18"


@pytest.fixture(scope="module")
def app_conn():
    db.reset_and_seed()
    import app.workflow  # noqa: F401  (admin creates LangGraph's tables first, as the deploy script does)
    db.grant_app_user(USER, PASSWORD)
    db.grant_app_user(USER, PASSWORD)                      # rerun of the deploy script must not fail
    info = conninfo_to_dict(config.DATABASE_URL)
    info.update(user=USER, password=PASSWORD)
    with psycopg.connect(make_conninfo(**info), autocommit=True) as c:
        yield c


def test_the_app_user_can_do_its_normal_work(app_conn):
    assert app_conn.execute("SELECT count(*) FROM invoices").fetchone()[0] > 0
    app_conn.execute("INSERT INTO runs (id, idempotency_key, customer_id, message, state) "
                     "VALUES ('00000000-0000-0000-0000-000000000018', 'k-t18', 'C1', 'hi', 'RECEIVED')")
    app_conn.execute("UPDATE runs SET state = 'REJECTED' WHERE id = '00000000-0000-0000-0000-000000000018'")
    app_conn.execute("SELECT nextval('sgr_numbers')")
    app_conn.execute("SELECT count(*) FROM checkpoints")


@pytest.mark.parametrize("statement", [
    "CREATE TABLE sneaky (x int)",
    "DROP TABLE runs",
    "TRUNCATE run_history",
    "DELETE FROM run_history",
    "ALTER TABLE runs ADD COLUMN x int",
])
def test_the_app_user_cannot_change_tables_or_erase_history(app_conn, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute(statement)
