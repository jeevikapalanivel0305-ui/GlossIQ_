"""
Microsoft Fabric SQL connector (temporary metadata source while Purview is unavailable).

Reads table and column metadata from a SQL database in Microsoft Fabric, or from the SQL
analytics endpoint of a Lakehouse or Warehouse. Read-only: it only runs SELECT queries on
INFORMATION_SCHEMA and sys catalog views, never on table data.

Signs in either as the person using GlossIQ (device code: they enter a code at
microsoft.com/devicelogin) or as a Microsoft Entra service principal (tenant ID, client ID,
client secret), through mssql-python, Microsoft's driver that ships its own ODBC layer (no separate install, works on
Streamlit Cloud). The service principal must be allowed into the database, e.g. a Fabric
workspace role, or in the database:  CREATE USER [<app name>] FROM EXTERNAL PROVIDER;
                                     ALTER ROLE db_datareader ADD MEMBER [<app name>];
"""
import re

_SYSTEM_SCHEMAS = {"sys", "INFORMATION_SCHEMA", "queryinsights", "guest"}


def normalize_server(server):
    """'tcp:host,1433', 'https://host/' or 'host' → 'host'."""
    s = (server or "").strip()
    s = re.sub(r"^(tcp:|https?://)", "", s, flags=re.I).strip("/")
    return s.split(",")[0].split(":")[0].strip()


def _brace(value):
    """Quote a connection-string value so ; and } in it are safe."""
    return "{" + str(value).replace("}", "}}") + "}"


SQL_SCOPE = "https://database.windows.net/.default"


def device_code_credential(tenant_id, show_code):
    """Credential that signs in as the person using GlossIQ: show_code(url, code) is called with the
    sign-in page and code to enter there. Keep the returned object for the session: it caches the token."""
    from azure.identity import DeviceCodeCredential

    def _prompt(verification_uri, user_code, expires_on):
        show_code(verification_uri, user_code)

    return DeviceCodeCredential(tenant_id=(tenant_id or "").strip() or None, prompt_callback=_prompt,
                                timeout=600)


class FabricSqlConnector:
    def __init__(self, server, database, tenant_id, client_id="", client_secret="", credential=None):
        """Sign in with an app registration (client_id + client_secret), or pass `credential`,
        e.g. from device_code_credential(), to sign in as a person."""
        self.server = normalize_server(server)
        self.database = (database or "").strip()
        self.tenant_id = (tenant_id or "").strip()
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self._credential = credential

    def _connect(self):
        if not (self.server and self.database):
            raise ValueError("Server and database are required.")
        if self._credential is None and not all([self.tenant_id, self.client_id, self.client_secret]):
            raise ValueError("Tenant ID, client ID and client secret are required, or sign in with your account.")
        try:
            import mssql_python
            from azure.identity import ClientSecretCredential
        except ImportError as e:
            raise RuntimeError(f"The Fabric SQL driver is not installed ({e}). Run: pip install mssql-python") from e
        if self._credential is None:   # reused, so its token is cached
            self._credential = ClientSecretCredential(self.tenant_id, self.client_id, self.client_secret)
        credential = self._credential
        conn_str = (f"Server={_brace('tcp:' + self.server + ',1433')};Database={_brace(self.database)};"
                    "Encrypt=yes;TrustServerCertificate=no;")
        try:
            return mssql_python.connect(conn_str, token_provider=credential, timeout=30)
        except Exception as e:
            raise RuntimeError(self._explain(e)) from e

    @staticmethod
    def _explain(err):
        msg = str(err)
        low = msg.lower()
        if "aadsts7000215" in low or "invalid client secret" in low:
            hint = "The client secret is wrong or expired."
        elif "aadsts90002" in low or "authority configuration" in low:
            hint = "The tenant ID is wrong."
        elif "aadsts700016" in low:
            hint = "The client ID is wrong, or the app isn't in this tenant."
        elif "device code" in low or "authorization_pending" in low or "expired_token" in low or "aadsts70016" in low:
            hint = "The sign-in with your account wasn't completed in time. Click Sign in again and enter the code."
        elif "acquire token" in low:
            hint = "Signing in failed. Check the tenant ID (and for an app registration, the client ID and secret)."
        elif "login failed" in low or "18456" in low:
            hint = ("Signed in, but this account isn't allowed into the database. It needs access to the Fabric "
                    "workspace or database (for an app: CREATE USER [<app name>] FROM EXTERNAL PROVIDER).")
        elif "4060" in low or "cannot open database" in low:
            hint = "The database name is wrong, or this account can't open it."
        elif "timeout" in low or "network" in low or "tcp provider" in low or "server was not found" in low:
            hint = "The server can't be reached. Check the server name (…database.fabric.microsoft.com) and network."
        else:
            hint = "Couldn't connect to the Fabric SQL database."
        return f"{hint} ({msg[:300]})"

    @staticmethod
    def _run(conn, sql, params=()):
        cur = conn.cursor()
        cur.execute(sql, params) if params else cur.execute(sql)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def _query(self, sql, params=()):
        conn = self._connect()
        try:
            return self._run(conn, sql, params)
        finally:
            conn.close()

    # ── public API ──────────────────────────────────────────────────────────
    def test_connection(self):
        """→ (ok, message)"""
        try:
            row = self._query("SELECT DB_NAME() AS db, SUSER_SNAME() AS login_name")[0]
            return True, f"Connected to database '{row['db']}' as {row['login_name']}."
        except Exception as e:
            return False, str(e)

    def list_schemas(self):
        rows = self._query("SELECT SCHEMA_NAME AS name FROM INFORMATION_SCHEMA.SCHEMATA ORDER BY SCHEMA_NAME")
        return [r["name"] for r in rows if r["name"] not in _SYSTEM_SCHEMAS and not r["name"].startswith("db_")]

    def list_tables(self, schema=None, keyword=""):
        """Tables and views → [{schema, name, table_type, full_name}]"""
        sql = ("SELECT TABLE_SCHEMA AS [schema], TABLE_NAME AS name, TABLE_TYPE AS table_type "
               "FROM INFORMATION_SCHEMA.TABLES WHERE 1=1")
        params = []
        if schema:
            sql += " AND TABLE_SCHEMA = ?"
            params.append(schema)
        if keyword:
            sql += " AND TABLE_NAME LIKE ?"
            params.append(f"%{keyword}%")
        sql += " ORDER BY TABLE_SCHEMA, TABLE_NAME"
        rows = self._query(sql, tuple(params))
        return [{**r, "table_type": "View" if r["table_type"] == "VIEW" else "Table",
                 "full_name": f"{r['schema']}.{r['name']}"}
                for r in rows if r["schema"] not in _SYSTEM_SCHEMAS]

    def get_columns_for(self, tables):
        """{(schema, table): [columns]} for several tables over one connection.
        A table that fails maps to an Exception instead of a list."""
        conn = self._connect()
        try:
            out = {}
            for schema, table in tables:
                try:
                    out[(schema, table)] = self._columns(conn, schema, table)
                except Exception as e:
                    out[(schema, table)] = e
            return out
        finally:
            conn.close()

    def get_columns(self, schema, table):
        """Columns in order → [{name, data_type, nullable, description}]"""
        result = self.get_columns_for([(schema, table)])[(schema, table)]
        if isinstance(result, Exception):
            raise result
        return result

    def _columns(self, conn, schema, table):
        rows = self._run(
            conn,
            "SELECT COLUMN_NAME AS name, DATA_TYPE AS data_type, CHARACTER_MAXIMUM_LENGTH AS max_len, "
            "NUMERIC_PRECISION AS prec, NUMERIC_SCALE AS scale, IS_NULLABLE AS nullable "
            "FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? ORDER BY ORDINAL_POSITION",
            (schema, table))
        descriptions = {}
        try:   # existing column descriptions (MS_Description), where the database has them
            for r in self._run(conn,
                    "SELECT c.name AS col, CAST(ep.value AS NVARCHAR(4000)) AS description "
                    "FROM sys.extended_properties ep "
                    "JOIN sys.columns c ON c.object_id = ep.major_id AND c.column_id = ep.minor_id "
                    "WHERE ep.class = 1 AND ep.name = 'MS_Description' AND ep.major_id = OBJECT_ID(?)",
                    (f"[{schema}].[{table}]",)):
                descriptions[r["col"]] = r["description"] or ""
        except Exception:
            pass
        out = []
        for r in rows:
            dt = r["data_type"]
            if r["max_len"]:
                dt += f"({'max' if r['max_len'] == -1 else r['max_len']})"
            elif dt in ("decimal", "numeric") and r["prec"] is not None:
                dt += f"({r['prec']},{r['scale'] or 0})"
            out.append({"name": r["name"], "data_type": dt, "nullable": r["nullable"] == "YES",
                        "description": descriptions.get(r["name"], "")})
        return out
