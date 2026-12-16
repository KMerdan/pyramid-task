"""Offline recovery report. Read the two implementations against one local database."""
import csv
from reader import query
import sqlite3
import sys


def export(path, out):
    db = sqlite3.connect('file:'+path+'?mode=ro',uri=True)
    try:
        db.execute('BEGIN')
        actions = query(db,'route')
        receipts = query(db,'receipt')
        writer = csv.writer(out)
        writer.writerow(['id','action','latest'])
        for (job, action),(key,payload) in zip(actions,receipts,strict=True):
            if job != key:
                raise ValueError('different keys')
            writer.writerow([job, action, payload])
    finally:
        db.close()


if __name__ == '__main__':
    export(sys.argv[1],sys.stdout)
