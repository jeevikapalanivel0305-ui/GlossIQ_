"""
GlossIQ projects. Each project has its own passcode and its own, completely separate glossary
data: Glossary Hub (SQLite + glossary_master.json), approval queue, AI suggestions and audit log.

  Demo        keeps the original files in backend/ (what GlossIQ had before projects existed)
  any other   backend/projects/<slug>/  (starts empty)

The current project is read from the Streamlit session (st.session_state.project_slug), so two
people signed in to different projects at the same time each see only their own project's data.
ProjectPath objects resolve to the current project's file every time they are used, so code that
does open(PATH) / os.path.exists(PATH) / sqlite3.connect(PATH) needs no other change.
"""
import json
import os
import re
import threading
from datetime import datetime, timezone

from backend import access_control as ac

_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECTS_PATH = os.path.join(_DIR, "projects.json")
PROJECTS_DIR = os.path.join(_DIR, "projects")
DEMO = "demo"
_lock = threading.Lock()


def _seed():
    """Starting projects and passcodes, from the [projects] section of Streamlit secrets
    (name = "passcode"), so no passcode is kept in the code. Only projects missing from
    projects.json are added."""
    try:
        import streamlit as st
        return {slugify(name): (name, str(code)) for name, code in (st.secrets.get("projects") or {}).items()}
    except Exception:
        return {}


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")[:40]


def _load():
    try:
        with open(PROJECTS_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    seed = _seed()
    if any(s not in data for s in seed):
        for slug, (name, code) in seed.items():
            data.setdefault(slug, {"name": name, "passcode": ac.hash_password(code),
                                   "created_by": None, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        _write(data)
    return data


def _write(data):
    tmp = PROJECTS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, PROJECTS_PATH)


def list_projects():
    """[(slug, name)], Demo first, then by name."""
    data = _load()
    return sorted(((s, p["name"]) for s, p in data.items()), key=lambda x: (x[0] != DEMO, x[1].lower()))


def name_of(slug):
    return _load().get(slug, {}).get("name", slug)


def exists(slug):
    return slug in _load()


def check_passcode(slug, passcode):
    p = _load().get(slug)
    return bool(p) and ac.check_password({"password": p["passcode"]}, passcode)


def create(name, passcode_hash, created_by):
    """Create a project (passcode already hashed). Returns its slug; raises ValueError if taken."""
    slug = slugify(name)
    with _lock:
        data = _load()
        if not slug or slug in data:
            raise ValueError("A project with this name already exists.")
        data[slug] = {"name": name.strip(), "passcode": passcode_hash, "created_by": created_by,
                      "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(data)
    os.makedirs(os.path.join(PROJECTS_DIR, slug), exist_ok=True)
    return slug


# ── Per-project file paths ──────────────────────────────────────────────────────────────────────
def current():
    """Slug of the project the current Streamlit session is signed in to (Demo outside a session)."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        if get_script_run_ctx() is not None:
            import streamlit as st
            slug = st.session_state.get("project_slug")
            if slug:
                return slug
    except Exception:
        pass
    return DEMO


def data_dir(slug=None):
    slug = slug or current()
    if slug == DEMO:
        return _DIR
    path = os.path.join(PROJECTS_DIR, slugify(slug) or DEMO)
    os.makedirs(path, exist_ok=True)
    return path


def path(filename, slug=None):
    return os.path.join(data_dir(slug), filename)


class ProjectPath(os.PathLike):
    """A data file of the current project; resolves on every use."""

    def __init__(self, filename):
        self.filename = filename

    def __fspath__(self):
        return path(self.filename)

    def __str__(self):
        return self.__fspath__()

    def __repr__(self):
        return f"ProjectPath({self.filename!r} -> {self.__fspath__()})"
