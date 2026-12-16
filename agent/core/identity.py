"""Local account provisioning and revocable server-side sessions."""
import hashlib
import hmac
import os
import re
import secrets
from contextlib import contextmanager
from threading import BoundedSemaphore

import pymysql

from database.import_airline import connect, DB_NAME

SESSION_SECONDS = 8 * 3600
_hash_slots = BoundedSemaphore(4)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _encode(password: str, salt: str) -> str:
    with _hash_slots:
        key = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=32768,
                             r=8, p=3, maxmem=64 << 20, dklen=32)
    return f"scrypt-v1:{salt}:{key.hex()}"


@contextmanager
def transaction():
    conn = connect()
    try:
        conn.select_db(os.getenv("MYSQL_DATABASE", DB_NAME))
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            # Cleanup scans must not gap-lock concurrent attempt/session inserts.
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            yield cur
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def provision(user_id: str, password: str | None):
    """Admin only. None disables access. Every change revokes existing sessions."""
    if password is not None and not 15 <= len(password) <= 128:
        raise ValueError("密码长度须为 15 到 128 个字符")
    encoded = _encode(password, secrets.token_hex(16)) if password is not None else None
    with transaction() as cur:
        cur.execute("SELECT user_id FROM users WHERE user_id=%s FOR UPDATE", (user_id,))
        if not cur.fetchone():
            raise ValueError("旅客档案不存在")
        if encoded:
            cur.execute("INSERT INTO auth_accounts(user_id,password_hash) VALUES(%s,%s) "
                        "ON DUPLICATE KEY UPDATE password_hash=%s,enabled=1", (user_id, encoded, encoded))
        else:
            cur.execute("UPDATE auth_accounts SET enabled=0 WHERE user_id=%s", (user_id,))
        cur.execute("DELETE FROM auth_sessions WHERE user_id=%s", (user_id,))
        cur.execute("DELETE FROM auth_attempts WHERE bucket=%s", (digest("user:" + user_id),))


class RateLimited(Exception):
    pass


def _allow(user_id: str, address: str):
    # Count before verifying, so concurrent guesses share the same limits.
    with transaction() as cur:
        cur.execute("DELETE FROM auth_attempts WHERE reset_at <= UTC_TIMESTAMP() LIMIT 100")
        for prefix, value, limit in (("ip:", address, 40), ("user:", user_id, 8)):
            bucket = digest(prefix + value)
            cur.execute("INSERT INTO auth_attempts VALUES(%s,1,UTC_TIMESTAMP()+INTERVAL 10 MINUTE) "
                        "ON DUPLICATE KEY UPDATE attempts=IF(reset_at<=UTC_TIMESTAMP(),1,attempts+1), "
                        "reset_at=IF(reset_at<=UTC_TIMESTAMP(),UTC_TIMESTAMP()+INTERVAL 10 MINUTE,reset_at)",
                        (bucket,))
            cur.execute("SELECT attempts FROM auth_attempts WHERE bucket=%s", (bucket,))
            if cur.fetchone()["attempts"] > limit:
                return False
        return True


def login(user_id: str, password: str, address: str, previous: str = "") -> str | None:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", user_id):
        return None
    if not _allow(user_id, address):
        raise RateLimited()
    with transaction() as cur:
        cur.execute("SELECT password_hash FROM auth_accounts WHERE user_id=%s AND enabled=1", (user_id,))
        account = cur.fetchone()
    # Spend the same KDF work on unknown/disabled accounts. Do not hold DB locks during it.
    stored = account["password_hash"] if account else "scrypt-v1:" + "0"*32 + ":" + "0"*64
    if not hmac.compare_digest(_encode(password, stored.split(":")[1]), stored) or not account:
        return None
    token = secrets.token_urlsafe(32)
    with transaction() as cur:
        cur.execute("SELECT user_id FROM auth_accounts WHERE user_id=%s AND enabled=1 "
                    "AND password_hash=%s FOR UPDATE", (user_id, stored))
        if not cur.fetchone():
            return None
        cur.execute("DELETE FROM auth_sessions WHERE expires_at<=UTC_TIMESTAMP() LIMIT 100")
        cur.execute("DELETE FROM auth_sessions WHERE token_hash=%s", (digest(previous),))
        cur.execute("INSERT INTO auth_sessions VALUES(%s,%s,UTC_TIMESTAMP()+INTERVAL %s SECOND,UTC_TIMESTAMP())",
                    (digest(token), user_id, SESSION_SECONDS))
        cur.execute("DELETE FROM auth_attempts WHERE bucket=%s", (digest("user:" + user_id),))
    return token


def resolve(token: str):
    if not token:
        return None
    with transaction() as cur:
        cur.execute("SELECT a.user_id,u.first_name,u.last_name,u.membership FROM auth_sessions s "
                    "JOIN auth_accounts a ON a.user_id=s.user_id JOIN users u ON u.user_id=a.user_id "
                    "WHERE s.token_hash=%s AND a.enabled=1 AND s.expires_at>UTC_TIMESTAMP() "
                    "AND s.last_seen>UTC_TIMESTAMP()-INTERVAL 30 MINUTE FOR UPDATE", (digest(token),))
        profile = cur.fetchone()
        if profile:
            cur.execute("UPDATE auth_sessions SET last_seen=UTC_TIMESTAMP() WHERE token_hash=%s", (digest(token),))
        return profile


def revoke(token: str):
    with transaction() as cur:
        cur.execute("DELETE FROM auth_sessions WHERE token_hash=%s", (digest(token),))
