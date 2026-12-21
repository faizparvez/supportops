"""Usage rows outlive their conversation, so cost stays countable after demo cleanup (AC21)."""

import psycopg
import pytest

from support.tenants import TwoTenants, set_tenant

pytestmark = pytest.mark.integration


# AC21 (ON DELETE SET NULL (conversation_id): only that column is cleared, as the app role)
def test_deleting_a_conversation_keeps_its_llm_call_and_tenant(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    a = two_tenants.a
    with app_conn.transaction():
        set_tenant(app_conn, a.id)
        app_conn.execute("DELETE FROM conversations WHERE id = %s", (a.conversation.id,))
        row = app_conn.execute(
            "SELECT tenant_id, conversation_id FROM llm_calls WHERE id = %s",
            (a.conversation.llm_call_id,),
        ).fetchone()
        messages = app_conn.execute(
            "SELECT count(*) FROM messages WHERE conversation_id = %s", (a.conversation.id,)
        ).fetchone()

    assert row == (a.id, None)
    assert messages == (0,), "messages go with their conversation"
