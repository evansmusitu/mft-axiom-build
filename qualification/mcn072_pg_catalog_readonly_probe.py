"""MCN-072 protected GitHub Runner catalog-only probe; never export PG credentials.

No automatic production schema changes, queries, or message operations beyond a
read-only catalog SELECT on a specifically named MCN-072 URL, when present.
"""
import os,json,hashlib,subprocess,shutil
from pathlib import Path

CANDIDATES = ["MCN072_PG_READONLY_URL", "MCN072_POSTGRES_READONLY_URL", "MCN072_DATABASE_READONLY_URL"]

def probe(env=None):
    env = os.environ if env is None else env
    keys = [k for k in CANDIDATES if env.get(k)]
    out = {'schema': 'musitu.mcn072.protected_pg_catalog_readonly.v1',
           'credential_name_present_count': len(keys),
           'postgresql_mutations': 0,
           'database_connection_authenticated': False,
           'deployed_queue_to_postgres_correspondence': False,
           'queue_delivery_message_join_verified': False,
           'lease_fairness_cursor_history_verified': False,
           'mcn072_qualified': False, 'commercial_ga': 'NO_GO',
           'operation': 'BEGIN READ ONLY / pg_catalog SELECT / ROLLBACK'}
    if len(keys) != 1:
        out['status'] = 'MCN072_READONLY_PG_SECRET_ABSENT' if not keys else 'AMBIGUOUS_MULTIPLE_MCN072_URLS'
        return out
    if shutil.which('psql') is None:
        out['status'] = 'PSQL_CLIENT_UNAVAILABLE'
        return out
    url = env[keys[0]]
    if not url.startswith(('postgresql://','postgres://')) or len(url)>4096 or any(c.isspace() for c in url):
        out['status']='READONLY_URL_MALFORMED'
        return out
    query = ("BEGIN READ ONLY; "
             "SELECT current_database(), current_setting('server_version_num'), "
             "(to_regclass('public.axiom_distributed_execution_jobs') IS NOT NULL)::int, "
             "(to_regclass('public.axiom_mcn072_journal_events') IS NOT NULL)::int, "
             "(to_regclass('public.axiom_mcn072_queue_delivery_links') IS NOT NULL)::int, "
             "(to_regclass('public.axiom_mcn072_journal_heads') IS NOT NULL)::int; "
             "ROLLBACK;")
    opts = dict(env, PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=5000 -c idle_in_transaction_session_timeout=5000', PGCONNECT_TIMEOUT='5')
    try:
        proc=subprocess.run(['psql','-XAt','-F','|','-v','ON_ERROR_STOP=1','-d',url,'-c',query],
            capture_output=True,text=True,timeout=18,env=opts)
    except (OSError,subprocess.TimeoutExpired):
        out['status']='DATABASE_CONNECT_TIMEOUT_OR_CLIENT_FAILURE'
        return out
    if proc.returncode != 0:
        out['status']='DATABASE_CONNECTION_OR_QUERY_DENIED'
        return out
    lines = [line.split('|') for line in proc.stdout.splitlines() if '|' in line]
    if len(lines)!=1 or len(lines[0])!=6:
        out['status']='CATALOG_RESULT_INVALID'
        return out
    db,version,*exists=lines[0]
    if len(db)>128 or not version.isdigit() or any(x not in ('0','1') for x in exists):
        out['status']='CATALOG_RESULT_INVALID'
        return out
    out.update({'status':'MCN072_PG_CATALOG_READ_ONLY',
        'database_connection_authenticated':True,
        'database_name_sha256':hashlib.sha256(db.encode()).hexdigest(),
        'pg_version_num':int(version),
        'scheduler_jobs_table_present':exists[0]=='1',
        'journal_events_table_present':exists[1]=='1',
        'queue_delivery_links_table_present':exists[2]=='1',
        'journal_heads_table_present':exists[3]=='1'})
    return out

if __name__=='__main__':
    d=probe();b=json.dumps(d,sort_keys=True,indent=2).encode()+b'\n';p=Path('mcn072-pg-readonly-catalog.json');p.write_bytes(b)
    Path(str(p)+'.sha256').write_text(hashlib.sha256(b).hexdigest()+'  '+p.name+'\n')
    print('MCN072_PG_CATALOG_STATUS',d['status'],'MCN072_NO_GO')
