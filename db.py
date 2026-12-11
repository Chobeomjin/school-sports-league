import os
import sqlite3

from flask import current_app, g


def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(current_app.config['DATABASE'])
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys = ON')
    return g.db


def close_db(e=None):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def init_db():
    """DB를 비우고 기본 종목 3개로 새로 만듭니다."""
    db = get_db()
    with current_app.open_resource('schema.sql') as f:
        db.executescript(f.read().decode('utf-8'))
    db.commit()


def migrate():
    """기존 DB에 새로 생긴 칸을 추가합니다. 데이터는 건드리지 않고, 여러 번 실행해도 안전합니다."""
    if not os.path.exists(current_app.config['DATABASE']):
        return  # 아직 DB가 없으면 init_db가 새 구조로 만듭니다.
    db = get_db()
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'event'").fetchone():
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(event)')}
    if 'format' not in cols:
        db.execute("ALTER TABLE event ADD COLUMN format TEXT NOT NULL DEFAULT 'knockout'")
    if 'legs' not in cols:
        db.execute('ALTER TABLE event ADD COLUMN legs INTEGER NOT NULL DEFAULT 1')
    db.commit()


def init_app(app):
    app.teardown_appcontext(close_db)
    with app.app_context():
        migrate()
