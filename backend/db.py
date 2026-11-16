"""Account-mode storage layer (SQLAlchemy).

Active only when DATABASE_URL is set; backend/app.py stays file-based otherwise.
Postgres (Neon) in production, SQLite for local development and tests.

Design notes:
- All timestamps are epoch MILLISECONDS stored in BigInteger columns: a 32-bit
  INTEGER overflows for epoch millis (found against real Postgres).
- Every row that holds user data is scoped by user_id; nothing is global.
- Snapshots are capped at 4 per user, history entries at 40 per user.
"""
import os
import time

from sqlalchemy import (BigInteger, Boolean, Column, ForeignKey, Integer,
                        String, create_engine, delete, func, select)
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.types import JSON

DATABASE_URL = os.environ.get('DATABASE_URL', '')

Base = declarative_base()

MAX_SNAPSHOTS = 4
MAX_HISTORY = 40


def _now_ms():
    return int(time.time() * 1000)


def _engine_url(url):
    # Neon/Render hand out postgres(ql)://; SQLAlchemy 2.x drives psycopg3 explicitly.
    if url.startswith('postgres://'):
        return 'postgresql+psycopg://' + url[len('postgres://'):]
    if url.startswith('postgresql://'):
        return 'postgresql+psycopg://' + url[len('postgresql://'):]
    return url


class User(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True)
    username = Column(String(80), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(10), nullable=False, default='member')  # 'admin' | 'member'
    disabled = Column(Boolean, nullable=False, default=False)
    pw_version = Column(Integer, nullable=False, default=1)  # bump kills other sessions
    created_at = Column(BigInteger, nullable=False, default=_now_ms)


class Dataset(Base):
    __tablename__ = 'datasets'
    user_id = Column(Integer, ForeignKey('users.id'), primary_key=True)
    source = Column(String(255))
    data = Column(JSON)  # {'items': [...]} plus any period metadata the app stores
    updated_at = Column(BigInteger, nullable=False, default=_now_ms)


class Record(Base):
    __tablename__ = 'records'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    data = Column(JSON, nullable=False)
    created_at = Column(BigInteger, nullable=False, default=_now_ms)


class Snapshot(Base):
    __tablename__ = 'snapshots'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    label = Column(String(255))
    data = Column(JSON, nullable=False)  # {'source', 'items', 'records': [...]}
    created_at = Column(BigInteger, nullable=False, default=_now_ms)


class HistoryEntry(Base):
    __tablename__ = 'history'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    action = Column(String(40), nullable=False)
    detail = Column(String(500))
    ts = Column(BigInteger, nullable=False, default=_now_ms)


_engine = None
_Session = None


from contextlib import contextmanager


@contextmanager
def session_scope():
    s = db()
    try:
        yield s
        s.commit()
    finally:
        s.close()


def init_db(url=None):
    """Create the engine/session factory and all tables. Idempotent."""
    global _engine, _Session
    url = _engine_url(url or DATABASE_URL)
    pre_ping = os.environ.get('VPA_NO_PREPING') != '1'
    _engine = create_engine(url, pool_pre_ping=pre_ping, connect_args={'connect_timeout': 10} if 'postgresql' in url else {})
    Base.metadata.create_all(_engine)
    _Session = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def db():
    if _Session is None:
        init_db()
    return _Session()


def get_user(s, uid):
    return s.get(User, uid)


def get_user_by_name(s, username):
    return s.execute(select(User).where(User.username == username)).scalar_one_or_none()


def bootstrap_admin(username, password_hash):
    """Seed the admin from env credentials ONLY when the users table is empty.

    Never resets or overwrites an existing user: a populated table returns None.
    """
    with session_scope() as s:
        if s.execute(select(func.count(User.id))).scalar() > 0:
            return None
        admin = User(username=username, password_hash=password_hash, role='admin',
                     pw_version=1, created_at=_now_ms())
        s.add(admin)
        s.flush()
        return admin


# ---- per-user dataset ----

def load_dataset(uid):
    with session_scope() as s:
        row = s.get(Dataset, uid)
        if not row or row.data is None:
            return None
        ds = dict(row.data)
        if row.source:
            ds['source'] = row.source
        return ds


def save_dataset(uid, ds):
    with session_scope() as s:
        row = s.get(Dataset, uid)
        data = {k: v for k, v in ds.items() if k != 'source'}
        if row:
            row.data = data
            row.source = ds.get('source')
            row.updated_at = _now_ms()
        else:
            row = Dataset(user_id=uid, data=data, source=ds.get('source'),
                          updated_at=_now_ms())
            s.add(row)


# ---- per-user manual records (ordered by id so delete-by-index is stable) ----

def load_records(uid):
    with session_scope() as s:
        rows = s.execute(select(Record).where(Record.user_id == uid)
                         .order_by(Record.id)).scalars().all()
        return [dict(r.data) for r in rows]


def add_record(uid, rec):
    with session_scope() as s:
        s.add(Record(user_id=uid, data=dict(rec), created_at=_now_ms()))


def delete_record(uid, index):
    with session_scope() as s:
        rows = s.execute(select(Record).where(Record.user_id == uid)
                         .order_by(Record.id)).scalars().all()
        if 0 <= index < len(rows):
            s.delete(rows[index])
            return True
        return False


def clear_records(uid):
    with session_scope() as s:
        s.execute(delete(Record).where(Record.user_id == uid))


# ---- snapshots (uploaded file sessions; capped) ----

def add_snapshot(uid, label, data):
    with session_scope() as s:
        snap = Snapshot(user_id=uid, label=label, data=data, created_at=_now_ms())
        s.add(snap)
        s.flush()
        extra = s.execute(
            select(Snapshot).where(Snapshot.user_id == uid)
            .order_by(Snapshot.created_at.desc(), Snapshot.id.desc())
            .offset(MAX_SNAPSHOTS)).scalars().all()
        for old in extra:
            s.delete(old)
        s.flush()
        return snap.id


def list_snapshots(uid):
    with session_scope() as s:
        rows = s.execute(select(Snapshot).where(Snapshot.user_id == uid)
                         .order_by(Snapshot.created_at.desc(), Snapshot.id.desc())).scalars().all()
        return [{'id': r.id, 'label': r.label, 'created_at': r.created_at} for r in rows]


def get_snapshot(uid, snap_id):
    with session_scope() as s:
        rows = s.execute(select(Snapshot).where(Snapshot.user_id == uid,
                                                Snapshot.id == snap_id)).scalars().all()
        if not rows:
            return None
        r = rows[0]
        return {'id': r.id, 'label': r.label, 'data': r.data, 'created_at': r.created_at}


# ---- history (capped) ----

def add_history(uid, action, detail=''):
    with session_scope() as s:
        s.add(HistoryEntry(user_id=uid, action=action, detail=(detail or '')[:500],
                           ts=_now_ms()))
        s.flush()
        extra = s.execute(
            select(HistoryEntry).where(HistoryEntry.user_id == uid)
            .order_by(HistoryEntry.ts.desc(), HistoryEntry.id.desc())
            .offset(MAX_HISTORY)).scalars().all()
        for old in extra:
            s.delete(old)


def list_history(uid):
    with session_scope() as s:
        rows = s.execute(select(HistoryEntry).where(HistoryEntry.user_id == uid)
                         .order_by(HistoryEntry.ts.desc(), HistoryEntry.id.desc())).scalars().all()
        return [{'action': r.action, 'detail': r.detail, 'ts': r.ts} for r in rows]
