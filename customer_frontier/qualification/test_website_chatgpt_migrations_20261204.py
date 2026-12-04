"""Independent SQLite migration/rollback rehearsal, synthetic rows only."""
import sqlite3
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]

def statements(path):
    pending=''
    for line in (ROOT/path).read_text().splitlines(keepends=True):
        pending+=line
        if sqlite3.complete_statement(pending):
            yield pending
            pending=''
    assert not pending.strip()

def apply(db,*paths):
    db.execute('BEGIN IMMEDIATE')
    try:
        for path in paths:
            for statement in statements(path):
                db.execute(statement)
        db.commit()
    except Exception:
        db.rollback()
        raise

class Migrations(unittest.TestCase):
    def accounts(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.execute('PRAGMA foreign_keys=ON')
        apply(db,'customer_frontier/qualification/fixtures/new_customer_authority_observed_20261203.sql','customer_frontier/qualification/fixtures/website_chatgpt_oauth_observed_20261204.sql')
        db.execute("INSERT INTO customers(id,email,plan) VALUES('old','old@example.test','enterprise')")
        db.execute("INSERT INTO oauth_clients VALUES('registered','[\"https://chatgpt.com/connector_platform_oauth_redirect\"]','ChatGPT','earlier')")
        db.commit();return db

    def test_additive_oauth_schema_preserves_all_existing_rows_and_definitions(self):
        db=self.accounts();old_schema=list(db.execute("SELECT type,name,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY name"))
        before={r[1]:list(db.execute('SELECT * FROM '+r[1])) for r in old_schema if r[0]=='table'}
        apply(db,'auth/keyless_customer_link_candidate.sql','auth/keyless_token_revocation_candidate.sql','auth/new_signup_oauth_routes_candidate.sql')
        for kind,name,ddl in old_schema:
            self.assertEqual(db.execute('SELECT type,sql FROM sqlite_schema WHERE name=?',(name,)).fetchone(),(kind,ddl))
        for name,rows in before.items():self.assertEqual(list(db.execute('SELECT * FROM '+name)),rows)
        self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_schema_collision_rolls_back_the_entire_additive_change(self):
        db=self.accounts();db.execute('CREATE TABLE oauth_signup_flow_routes_v1(wrong TEXT)');db.commit()
        before=list(db.iterdump())
        with self.assertRaises(sqlite3.OperationalError):
            apply(db,'auth/keyless_customer_link_candidate.sql','auth/keyless_token_revocation_candidate.sql','auth/new_signup_oauth_routes_candidate.sql')
        self.assertEqual(list(db.iterdump()),before)

    def test_new_stage_namespace_preserves_existing_signup_reservations_and_schema(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        apply(db,'customer_frontier/customer_control_plane/schema.sql','customer_frontier/customer_control_plane/new_customer_accounts_candidate.sql')
        original={r[0]:r[1] for r in db.execute("SELECT name,sql FROM sqlite_schema WHERE sql IS NOT NULL")}
        apply(db,'auth/new_signup_handoff_candidate.sql')
        for name,ddl in original.items():self.assertEqual(db.execute('SELECT sql FROM sqlite_schema WHERE name=?',(name,)).fetchone()[0],ddl)
        self.assertEqual(db.execute('SELECT count(*) FROM customer_signup_reservations_v1').fetchone()[0],0)
        self.assertEqual(db.execute('SELECT count(*) FROM oauth_signup_handoffs_v1').fetchone()[0],0)

    def test_failing_handoff_batch_rolls_back_terminal_transition_without_erasing_history(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close);apply(db,'auth/new_signup_handoff_candidate.sql')
        db.execute('INSERT INTO oauth_signup_handoffs_v1(id,flow_id,flow_sha256,browser_sha256,created_at_ms,expires_at_ms) VALUES(?,?,?,?,?,?)',('H'*43,'flow_'+'F'*32,'a'*64,'b'*64,1000,301000));db.commit()
        db.execute('BEGIN IMMEDIATE')
        db.execute("UPDATE oauth_signup_handoffs_v1 SET status='consent',session_hash=?,session_version=1,mapping_sha256=?,consent_sha256=?",('c'*64,'d'*64,'e'*64))
        with self.assertRaises(sqlite3.IntegrityError):db.execute('DELETE FROM oauth_signup_handoffs_v1')
        db.rollback();self.assertEqual(db.execute('SELECT status,session_hash FROM oauth_signup_handoffs_v1').fetchone(),('requested',None))

if __name__=='__main__':unittest.main()
