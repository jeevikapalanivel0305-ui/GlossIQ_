"""
Durable store for GlossIQ's user accounts and roles, in an Azure SQL or Fabric SQL database.

Without it, users live in backend/rbac_store.json on the server's disk, and Streamlit Cloud
resets that file to the GitHub copy on every reboot or redeploy, so users added in the app
are lost. When [user_store] is set in Streamlit secrets, users and roles are kept in the
table dbo.glossiq_store instead (one row, key 'rbac', the same JSON as rbac_store.json).

    [user_store]
    server        = "<server>.database.windows.net"   # or the Fabric SQL database's server
    database      = "<database>"
    tenant_id     = "<tenant id>"
    client_id     = "<app registration client id>"
    client_secret = "<app registration client secret>"

The app registration must be a user of that database and able to create the table once:
    CREATE USER [<app name>] FROM EXTERNAL PROVIDER;
    ALTER ROLE db_datareader ADD MEMBER [<app name>];
    ALTER ROLE db_datawriter ADD MEMBER [<app name>];
    ALTER ROLE db_ddladmin   ADD MEMBER [<app name>];   -- only until the table exists

The first time the table is empty, it is filled from backend/rbac_store.json.
"""
import json
import os
import threading
import time

TABLE = "dbo.glossiq_store"
RBAC_KEY = "rbac"
CACHE_SECONDS = 15
_FIELDS = ("server", "database", "tenant_id", "client_id", "client_secret")

_lock = threading.Lock()
_cache = {}            # key -> (time, value)
_connector = None      # reused so its access token is cached
_table_ready = False


class UserStoreError(RuntimeError):
    pass


def settings():
    try:
        import streamlit as st
        cfg = dict(st.secrets.get("user_store") or {})
    except Exception:
        return None
    return cfg if all(str(cfg.get(k, "")).strip() for k in _FIELDS) else None


def enabled():
    return settings() is not None


def _connect():
    global _connector
    if _connector is None:
        from backend.fabric_sql_connector import FabricSqlConnector
        cfg = settings()
        _connector = FabricSqlConnector(cfg["server"], cfg["database"], cfg["tenant_id"],
                                        cfg["client_id"], cfg["client_secret"])
    return _connector._connect()


def _ensure_table(cur):
    global _table_ready
    if not _table_ready:
        cur.execute(f"IF OBJECT_ID(N'{TABLE}', N'U') IS NULL "
                    f"CREATE TABLE {TABLE} ([key] NVARCHAR(100) NOT NULL PRIMARY KEY, "
                    "[value] NVARCHAR(MAX) NOT NULL, updated_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME())")
        _table_ready = True


def _get(key):
    conn = _connect()
    try:
        cur = conn.cursor()
        _ensure_table(cur)
        cur.execute(f"SELECT [value] FROM {TABLE} WHERE [key] = ?", (key,))
        row = cur.fetchone()
        conn.commit()
        return row[0] if row else None
    finally:
        conn.close()


def _put(key, value):
    conn = _connect()
    try:
        cur = conn.cursor()
        _ensure_table(cur)
        cur.execute(f"UPDATE {TABLE} SET [value] = ?, updated_at = SYSUTCDATETIME() WHERE [key] = ?", (value, key))
        if cur.rowcount == 0:
            cur.execute(f"INSERT INTO {TABLE} ([key], [value]) VALUES (?, ?)", (key, value))
        conn.commit()
    finally:
        conn.close()


def load_rbac(seed_path):
    """The stored {"users", "roles"} document. Filled from seed_path the first time."""
    with _lock:
        hit = _cache.get(RBAC_KEY)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return json.loads(hit[1])
        try:
            raw = _get(RBAC_KEY)
            if raw is None:
                seed = {}
                if os.path.exists(seed_path):
                    with open(seed_path, "r") as f:
                        seed = json.load(f)
                raw = json.dumps({"users": seed.get("users", {}), "roles": seed.get("roles", {})})
                _put(RBAC_KEY, raw)
        except Exception as e:
            if hit:                 # brief outage: keep working from the last good copy
                return json.loads(hit[1])
            raise UserStoreError(f"The user store (SQL database) can't be reached: {e}") from e
        _cache[RBAC_KEY] = (time.time(), raw)
        return json.loads(raw)


def save_rbac(users, roles):
    raw = json.dumps({"users": users, "roles": roles})
    with _lock:
        try:
            _put(RBAC_KEY, raw)
        except Exception as e:
            raise UserStoreError(f"Saving users to the user store (SQL database) failed: {e}") from e
        _cache[RBAC_KEY] = (time.time(), raw)
