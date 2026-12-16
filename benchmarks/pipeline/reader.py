from pathlib import Path
import sqlite3


def query(db, name):
    sql = Path(name+'.sql').read_text().strip().rstrip(';')
    if not sql.lower().startswith('select'):
        raise ValueError('SELECT expected')
    def permit(op, table, column, schema, source):
        if op == sqlite3.SQLITE_SELECT or (op == sqlite3.SQLITE_READ and table in ('jobs','receipts')):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    db.set_authorizer(permit)
    ticks = iter(range(50000))
    db.set_progress_handler(lambda: next(ticks, None) is None, 1000)
    return db.execute(sql).fetchall()
