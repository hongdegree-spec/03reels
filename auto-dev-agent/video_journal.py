"""Owned durable video adapter journal; no device routing or credentials."""
from contextlib import contextmanager,closing
import sqlite3
from pathlib import Path
from video_cloud import require

class Journal:
    def __init__(self,database):
        database=Path(database).absolute();owner=type(self).__name__
        require(database.resolve()==database and database.parent.is_dir(),'ISOLATED_ADAPTER_DATABASE_PATH_REQUIRED')
        if database.exists():
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as existing:
                try:record=existing.execute('SELECT owner FROM official_adapter_ownership').fetchall()
                except sqlite3.Error:raise ValueError('UNRELATED_DATABASE_MUST_NOT_BE_OPENED_FOR_WRITING') from None
                require(record==[(owner,)],'DIFFERENT_ADAPTER_DATABASE_OWNER')
        self.db=sqlite3.connect(database,timeout=10,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS official_adapter_ownership(owner TEXT PRIMARY KEY)')
        self.db.execute('INSERT OR IGNORE INTO official_adapter_ownership VALUES(?)',(owner,))
    @contextmanager
    def transaction(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:yield;self.db.commit()
        except BaseException:self.db.rollback();raise
    def close(self):self.db.close()

