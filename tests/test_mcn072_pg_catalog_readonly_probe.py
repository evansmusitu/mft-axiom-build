import unittest
from unittest.mock import patch,MagicMock
import mcn072_pg_catalog_readonly_probe as m

class TestCatalogGate(unittest.TestCase):
    def test_missing_secret_fails_closed(self):
        d=m.probe({})
        self.assertEqual(d['status'],'MCN072_READONLY_PG_SECRET_ABSENT')
        self.assertFalse(d['database_connection_authenticated'])

    def test_two_named_urls_ambiguous(self):
        d=m.probe({m.CANDIDATES[0]:'postgresql://one',m.CANDIDATES[1]:'postgresql://two'})
        self.assertEqual(d['status'],'AMBIGUOUS_MULTIPLE_MCN072_URLS')

    def test_valid_readonly_catalog_not_accepted_as_queue_link(self):
        q=MagicMock(returncode=0,stdout='BEGIN\naxiomdb|170012|1|1|1|1\nROLLBACK\n')
        with patch.object(m.shutil,'which',return_value='/usr/bin/psql'),patch.object(m.subprocess,'run',return_value=q) as run:
            d=m.probe({m.CANDIDATES[0]:'postgresql://dbuser:secret@example/axiomdb'})
        self.assertTrue(d['database_connection_authenticated'])
        self.assertTrue(d['journal_events_table_present'])
        self.assertFalse(d['deployed_queue_to_postgres_correspondence'])
        self.assertFalse(d['mcn072_qualified'])
        args=run.call_args.args[0]
        self.assertIn('BEGIN READ ONLY', args[-1])
        self.assertIn('ROLLBACK', args[-1])

    def test_connect_denied_does_not_expose_secret(self):
        q=MagicMock(returncode=1,stdout='',stderr='psql: password rejected postgresql://secret')
        with patch.object(m.shutil,'which',return_value='/usr/bin/psql'),patch.object(m.subprocess,'run',return_value=q):
            d=m.probe({m.CANDIDATES[0]:'postgresql://u:secret@localhost/db'})
        self.assertNotIn('secret',str(d))
        self.assertEqual(d['status'],'DATABASE_CONNECTION_OR_QUERY_DENIED')

if __name__=='__main__':unittest.main()
