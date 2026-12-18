"""
Tidy 2.0 rulebook: one YAML file per person (tidy-rules.yaml) that people and the assistant can read and edit.

Sections: drives, owners (with clients), projects, routes, templates, guidance.
- Lives in Tidy's data folder by default; settings.json "rules_dir" can point it at a synced folder (Dropbox).
- Every change is saved only with the person's yes (propose_rule ... confirmed=True in tidy_server).
- Before every change a timestamped copy goes to <rules folder>/history/.
- Saving re-reads the file first and refuses if it changed since it was read (another PC or a hand edit),
  so nobody's changes get overwritten. Dropbox "conflicted copy" files are reported.
- Hand edits keep their comments and order (ruamel.yaml round-trip).
No MCP imports here: the Tidy window uses this module too.
"""
from __future__ import annotations

import datetime as _dt
import glob
import hashlib
import io
import json
import os
import re
import shutil
import sys
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

MAC = sys.platform == "darwin"
HOME = Path(os.path.expanduser("~"))
if os.environ.get("LOCALAPPDATA"):
    DATA = Path(os.environ["LOCALAPPDATA"]) / "Tidy"
elif MAC:
    DATA = HOME / "Library" / "Application Support" / "Tidy"
else:
    DATA = HOME / "AppData" / "Local" / "Tidy"
SETTINGS_FILE = DATA / "settings.json"
NOTES_FILE = DATA / "tidy_notes.md"     # Tidy 1.x notes, moved into the rulebook on first start
RULES_NAME = "tidy-rules.yaml"
SECTIONS = ["drives", "owners", "projects", "routes", "templates", "guidance"]
ROUTE_MATCH_KEYS = {"ext", "name", "glob", "regex", "keywords", "from", "size_min_mb", "size_max_mb",
                    "after", "before", "kind", "looks_like"}
KINDS = {"image", "video", "audio", "3d", "document", "code", "installer", "archive", "font", "project-file"}
DIGEST_MAX = 1500

_yaml = YAML()
_yaml.preserve_quotes = True
_yaml.indent(mapping=2, sequence=4, offset=2)
_yaml.width = 120

HEADER = """\
# Tidy rulebook - how this person organizes files. Tidy and the assistant read it before filing anything.
# You can edit it by hand; keep the sections. Changes the assistant makes need your yes first,
# and a copy of the old file goes to the history folder next to this one.
"""


class Conflict(Exception):
    """The rulebook changed on disk since it was read (another PC, Dropbox, or a hand edit)."""


# ---------------------------------------------------------------- settings / location
def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(s: dict):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)


def rules_dir() -> Path:
    d = load_settings().get("rules_dir")
    return Path(d) if d else DATA


def rules_path() -> Path:
    return rules_dir() / RULES_NAME


def history_dir() -> Path:
    return rules_dir() / "history"


# ---------------------------------------------------------------- read / write
def _hash(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:12]


def _empty() -> CommentedMap:
    m = CommentedMap()
    m["version"] = 2
    for s in SECTIONS:
        m[s] = CommentedSeq()
    return m


def _today() -> str:
    return _dt.date.today().isoformat()


def _migrate_notes(data) -> list[str]:
    """Tidy 1.x notes -> guidance lines (source: imported). Returns the imported texts."""
    if not NOTES_FILE.exists():
        return []
    texts = [ln[2:].strip() for ln in NOTES_FILE.read_text(encoding="utf-8-sig").splitlines()
             if ln.startswith("- ") and ln[2:].strip()]
    for t in texts:
        g = CommentedMap()
        g["text"] = t
        g["source"] = "imported"
        g["added"] = _today()
        data["guidance"].append(g)
    return texts


def load() -> tuple[CommentedMap, str]:
    """(rulebook, version). Creates the file the first time (moving old notes in)."""
    p = rules_path()
    if not p.exists():
        data = _empty()
        imported = _migrate_notes(data)
        p.parent.mkdir(parents=True, exist_ok=True)
        _write(p, data)
        if imported:
            try:   # keep the old notes file as a backup, out of the way
                NOTES_FILE.replace(NOTES_FILE.with_name("tidy_notes (moved into tidy-rules.yaml).md"))
            except OSError:
                pass
    raw = p.read_bytes()
    data = _yaml.load(raw.decode("utf-8-sig")) or _empty()
    if not isinstance(data, dict):
        raise ValueError(f"{p} isn't a rulebook (expected sections like routes:, projects:)")
    for s in SECTIONS:
        if data.get(s) is None:
            data[s] = CommentedSeq()
    return data, _hash(raw)


def _dump(data) -> str:
    buf = io.StringIO()
    _yaml.dump(data, buf)
    text = buf.getvalue()
    return text if text.startswith("#") else HEADER + text


def _write(p: Path, data):
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(_dump(data), encoding="utf-8")
    os.replace(tmp, p)


def save(data, expected_version: str, reason: str) -> str:
    """Write the rulebook if nobody changed it since `expected_version`. Backs up the old file first."""
    p = rules_path()
    current = _hash(p.read_bytes()) if p.exists() else None
    if current is not None and current != expected_version:
        raise Conflict("The rulebook changed since it was read (another PC, Dropbox or a hand edit). "
                       "Read it again and redo the change.")
    if p.exists():
        h = history_dir()
        h.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y-%m-%d %H%M%S")
        safe = re.sub(r"[^\w\- ]+", "", reason)[:40].strip()
        dest = h / f"{stamp} before {safe}.yaml"
        n = 2
        while dest.exists():
            dest = h / f"{stamp} before {safe} ({n}).yaml"
            n += 1
        shutil.copy2(p, dest)
    _write(p, data)
    return _hash(p.read_bytes())


def conflicted_copies() -> list[str]:
    """Dropbox/OneDrive/Google Drive leave '... (conflicted copy ...)' files when two PCs save at once."""
    d = rules_dir()
    pats = ["tidy-rules*conflicted copy*.yaml", "tidy-rules*onflict*.yaml", "tidy-rules (*).yaml"]
    found = set()
    for pat in pats:
        found.update(glob.glob(str(d / pat)))
    return sorted(f for f in found if os.path.basename(f) != RULES_NAME)


def as_text(section: str | None = None) -> str:
    data, _ = load()
    if section:
        sub = CommentedMap()
        sub[section] = data.get(section, CommentedSeq())
        buf = io.StringIO()
        _yaml.dump(sub, buf)
        return buf.getvalue()
    return _dump(data)


# ---------------------------------------------------------------- paths in rules
_PATHISH = re.compile(r"(?:[A-Za-z]:\\[^\n,;\"']*|~?/[^\n,;\"']+)")


def _owner(data, name):
    for o in data.get("owners") or []:
        if str(o.get("name", "")).lower() == str(name).lower():
            return o
    return None


def expand(path: str, data=None, project=None) -> str:
    """{owner} -> the owner's light folder, {light} -> the project's light folder, ~ -> home."""
    if not path:
        return path
    out = str(path)
    if project is not None and data is not None:
        if "{owner}" in out:
            o = _owner(data, project.get("owner", ""))
            if o and o.get("light"):
                base = str(o["light"])
                c = next((c for c in (o.get("clients") or [])
                          if str(c.get("name", "")).lower() == str(project.get("client", "")).lower()), None)
                if c and c.get("folder"):
                    base = str(c["folder"])
                out = out.replace("{owner}", base)
        if "{light}" in out and project.get("light"):
            out = out.replace("{light}", expand(str(project["light"]), data, project))
    return os.path.expanduser(out)


def _all_paths(data):
    """Yield (where, rule_id, path) for every folder the rulebook points at."""
    for d in data.get("drives") or []:
        if d.get("root"):
            yield f"drive {d.get('role', '')}".strip(), str(d.get("root")), str(d["root"])
    for o in data.get("owners") or []:
        if o.get("light"):
            yield f"owner {o.get('name')}", f"owner:{o.get('name')}", str(o["light"])
        for c in o.get("clients") or []:
            if c.get("folder"):
                yield f"client {c.get('name')}", f"client:{c.get('name')}", str(c["folder"])
    for p in data.get("projects") or []:
        if str(p.get("status", "")).lower() == "archived":
            continue
        for key in ("light", "heavy", "references"):
            if p.get(key):
                yield f"project {p.get('name')} ({key})", f"project:{p.get('name')}", expand(str(p[key]), data, p)
    for r in data.get("routes") or []:
        if r.get("to"):
            yield f"route {r.get('id')}", str(r.get("id")), str(r["to"])
    for i, g in enumerate(data.get("guidance") or [], 1):
        text = g.get("text") if isinstance(g, dict) else str(g)
        for m in _PATHISH.findall(text or ""):
            yield f"guidance {i}", f"guidance:{i}", m.strip().rstrip(".")


def _template_path(path: str) -> bool:
    return "{" in path or "<" in path


def _moved_to(path: str, jobs_dir: Path):
    """If a Tidy job moved this folder (or a parent of it), where did it go? Newest job first."""
    n = os.path.normcase(os.path.normpath(path))
    try:
        files = sorted(jobs_dir.glob("*.json"), reverse=True)[:400]
    except OSError:
        return None
    for jf in files:
        try:
            job = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if job.get("undone"):
            continue
        for op in job.get("ops", []):
            if op.get("op") != "move":
                continue
            src = os.path.normcase(os.path.normpath(op.get("from", "")))
            if n == src:
                return op.get("to")
            if n.startswith(src + os.sep):
                return op.get("to") + path[len(op.get("from", "")):]
    return None


def check(jobs_dir: Path | None = None, unused_days: int = 180) -> dict:
    """Stale rules (folders that don't exist), rules needing review, unused rules, conflicted copies."""
    data, version = load()
    stale, seen = [], set()
    for where, rid, path in _all_paths(data):
        if not path or _template_path(path) or (rid, path) in seen:
            continue
        seen.add((rid, path))
        if not os.path.exists(os.path.expanduser(path)):
            item = {"rule": rid, "where": where, "path": path}
            if jobs_dir is not None:
                new = _moved_to(path, jobs_dir)
                if new and os.path.exists(new):
                    item["moved_to"] = new
            stale.append(item)
    review = [str(r.get("id")) for r in data.get("routes") or [] if r.get("needs_review")]
    cutoff = _dt.date.today() - _dt.timedelta(days=unused_days)
    unused = []
    for r in data.get("routes") or []:
        last = r.get("last_used") or r.get("added")
        try:
            d = _dt.date.fromisoformat(str(last)[:10])
        except ValueError:
            continue
        if d < cutoff:
            unused.append(str(r.get("id")))
    return {"stale": stale, "needs_review": review, "unused": unused,
            "conflicted_copies": conflicted_copies(), "file": str(rules_path()), "version": version}


# ---------------------------------------------------------------- digest
def digest(stale_count: int | None = None) -> dict:
    """Short summary that rides along with listing/scan/move results so any assistant follows the rules."""
    try:
        data, _ = load()
    except Exception as e:  # noqa
        return {"error": f"rulebook can't be read: {e}"}
    lines = []
    for d in data.get("drives") or []:
        lines.append(f"drive {d.get('root')}: {d.get('role', '')}{' - ' + str(d['note']) if d.get('note') else ''}")
    for o in data.get("owners") or []:
        cl = ", ".join(str(c.get("name")) for c in (o.get("clients") or []))
        lines.append(f"owner {o.get('name')}: {o.get('light', '')}{' (clients: ' + cl + ')' if cl else ''}")
    act = [str(p.get("name")) for p in data.get("projects") or [] if str(p.get("status", "active")) != "archived"]
    if act:
        lines.append("projects: " + ", ".join(act))
    for g in data.get("guidance") or []:
        lines.append("rule: " + str(g.get("text") if isinstance(g, dict) else g))
    out = {"routes": len(data.get("routes") or []), "rules": []}
    total = 0
    for ln in lines:
        if total + len(ln) > DIGEST_MAX:
            out["rules"].append("... (more: call rules)")
            break
        out["rules"].append(ln)
        total += len(ln)
    if stale_count:
        out["stale_rules"] = stale_count
    if conflicted_copies():
        out["warning"] = "A conflicted copy of the rulebook exists - call check_rules."
    return out


# ---------------------------------------------------------------- changes (applied only after the person's yes)
def _next_route_id(data) -> str:
    nums = [int(m.group(1)) for r in data.get("routes") or []
            if (m := re.fullmatch(r"r(\d+)", str(r.get("id", ""))))]
    return f"r{max(nums, default=0) + 1}"


def _val(v):
    if isinstance(v, dict):
        return _cm(v)
    if isinstance(v, (list, tuple)):
        seq = CommentedSeq(_val(x) for x in v)
        if all(not isinstance(x, (dict, list, tuple)) for x in v):
            seq.fa.set_flow_style()        # short lists stay on one line: [exe, msi]
        return seq
    return v


def _cm(d: dict) -> CommentedMap:
    m = CommentedMap()
    for k, v in d.items():
        m[k] = _val(v)
    return m


def _find(seq, key, value):
    for i, item in enumerate(seq or []):
        if isinstance(item, dict) and str(item.get(key, "")).lower() == str(value).lower():
            return i, item
    return None, None


def _check_route(match: dict, to: str):
    if not isinstance(match, dict) or not match:
        raise ValueError("A route needs 'match' with at least one of: " + ", ".join(sorted(ROUTE_MATCH_KEYS)))
    bad = set(match) - ROUTE_MATCH_KEYS
    if bad:
        raise ValueError(f"Unknown match field(s) {sorted(bad)}. Use: {sorted(ROUTE_MATCH_KEYS)}")
    if "regex" in match:
        re.compile(str(match["regex"]))
    if "kind" in match:
        kinds = match["kind"] if isinstance(match["kind"], list) else [match["kind"]]
        if set(map(str, kinds)) - KINDS:
            raise ValueError(f"kind must be one of {sorted(KINDS)}")
    if not to:
        raise ValueError("A route needs 'to' (the folder files go to).")


def apply_change(data, kind: str, action: str, item: dict, target: str = "", source: str = "told",
                 job_id: str | None = None) -> str:
    """Change `data` in memory and return one line describing the change. Raises ValueError if it can't."""
    kind, action, item = kind.lower(), action.lower(), dict(item or {})
    if action not in ("add", "change", "retire"):
        raise ValueError("action must be add, change or retire")
    stamp = {"source": source, "added": _today()}
    if job_id:
        stamp["job"] = job_id

    if kind == "route":
        routes = data["routes"]
        if action == "add":
            _check_route(item.get("match"), item.get("to"))
            r = CommentedMap()
            r["id"] = _next_route_id(data)
            r["match"] = _cm(item["match"])
            r["to"] = str(item["to"])
            if item.get("note"):
                r["note"] = str(item["note"])
            for k, v in stamp.items():
                r[k] = v
            r["hits"] = 0
            r["last_used"] = None
            routes.append(r)
            return f"added route {r['id']}: {dict(item['match'])} -> {r['to']}"
        i, r = _find(routes, "id", target)
        if r is None:
            raise ValueError(f"No route {target!r}. Routes: {[x.get('id') for x in routes]}")
        if action == "retire":
            routes.pop(i)
            return f"retired route {target} (copy kept in history)"
        if "match" in item:
            _check_route(item["match"], item.get("to", r.get("to")))
            r["match"] = _cm(item["match"])
        for k in ("to", "note", "needs_review"):
            if k in item:
                r[k] = _val(item[k])
        return f"changed route {target}: {item}"

    if kind == "guidance":
        g = data["guidance"]
        if action == "add":
            text = " ".join(str(item.get("text", "")).split())
            if not text:
                raise ValueError("guidance needs text")
            if any(str(x.get("text") if isinstance(x, dict) else x).lower() == text.lower() for x in g):
                return "already in the rulebook"
            m = CommentedMap()
            m["text"] = text
            for k, v in stamp.items():
                m[k] = v
            g.append(m)
            return f"added guidance: {text}"
        idx = _guidance_index(g, target)
        old = g[idx]
        if action == "retire":
            g.pop(idx)
            return f"retired guidance: {old.get('text') if isinstance(old, dict) else old}"
        text = " ".join(str(item.get("text", "")).split())
        if isinstance(old, dict):
            old["text"] = text
        else:
            g[idx] = text
        return f"changed guidance {idx + 1}: {text}"

    if kind in ("drive", "owner", "project"):
        sect = {"drive": "drives", "owner": "owners", "project": "projects"}[kind]
        key = "root" if kind == "drive" else "name"
        seq = data[sect]
        if action == "add":
            if not item.get(key):
                raise ValueError(f"a {kind} needs '{key}'")
            if _find(seq, key, item[key])[1] is not None:
                raise ValueError(f"{kind} {item[key]!r} is already in the rulebook - use change")
            if kind == "project":
                item.setdefault("status", "active")
                if item.get("owner") and _owner(data, item["owner"]) is None:
                    raise ValueError(f"No owner {item['owner']!r}. Add the owner first.")
            m = _cm(item)
            for k, v in stamp.items():
                m.setdefault(k, v)
            seq.append(m)
            return f"added {kind} {item[key]}"
        i, cur = _find(seq, key, target or item.get(key))
        if cur is None:
            raise ValueError(f"No {kind} {target or item.get(key)!r}")
        if action == "retire":
            seq.pop(i)
            return f"retired {kind} {cur.get(key)}"
        for k, v in item.items():
            cur[k] = _val(v)
        return f"changed {kind} {cur.get(key)}: {item}"

    if kind == "client":
        o = _owner(data, item.get("owner") or "")
        if o is None:
            raise ValueError("a client needs 'owner' (an owner already in the rulebook)")
        if o.get("clients") is None:
            o["clients"] = CommentedSeq()
        seq = o["clients"]
        name = target or item.get("name")
        if action == "add":
            if not item.get("name"):
                raise ValueError("a client needs 'name'")
            m = _cm({k: v for k, v in item.items() if k != "owner"})
            seq.append(m)
            return f"added client {item['name']} under {o.get('name')}"
        i, cur = _find(seq, "name", name)
        if cur is None:
            raise ValueError(f"No client {name!r} under {o.get('name')}")
        if action == "retire":
            seq.pop(i)
            return f"retired client {name}"
        for k, v in item.items():
            if k != "owner":
                cur[k] = v
        return f"changed client {name}"

    if kind == "keyword":
        i, p = _find(data["projects"], "name", target or item.get("project"))
        if p is None:
            raise ValueError(f"No project {target or item.get('project')!r}")
        words = [str(w).strip().lower() for w in (item.get("keywords") or [item.get("keyword")]) if w]
        if not words:
            raise ValueError("give keywords: [...]")
        if p.get("keywords") is None:
            p["keywords"] = _val([])
        kw = p["keywords"]
        if action == "retire":
            for w in words:
                for k in list(kw):
                    if str(k).lower() == w:
                        kw.remove(k)
            return f"removed keywords {words} from {p.get('name')}"
        added = [w for w in words if w not in [str(k).lower() for k in kw]]
        kw.extend(added)
        return f"added keywords {added} to {p.get('name')}" if added else "keywords already there"

    if kind == "template":
        seq = data["templates"]
        if action == "add":
            if not item.get("type"):
                raise ValueError("a template needs 'type' (film, app, client job ...)")
            seq.append(_cm(item))
            return f"added template {item['type']}"
        i, cur = _find(seq, "type", target or item.get("type"))
        if cur is None:
            raise ValueError(f"No template {target!r}")
        if action == "retire":
            seq.pop(i)
            return f"retired template {target}"
        for k, v in item.items():
            cur[k] = v
        return f"changed template {cur.get('type')}"

    raise ValueError("kind must be one of route, guidance, keyword, drive, owner, client, project, template")


def _guidance_index(g, target) -> int:
    if str(target).isdigit():
        i = int(target) - 1
        if 0 <= i < len(g):
            return i
        raise ValueError(f"There is no guidance line {target}")
    t = str(target).lower().strip()
    hits = [i for i, x in enumerate(g) if t and t in str(x.get("text") if isinstance(x, dict) else x).lower()]
    if len(hits) != 1:
        raise ValueError("Say which guidance line (number or unique words); " +
                         (f"{len(hits)} match" if hits else "none match"))
    return hits[0]


def move_rulebook(new_dir: str) -> dict:
    """Point Tidy at a rulebook folder (e.g. in Dropbox). Copies the current file and its history there,
    unless that folder already has a rulebook (another PC moved first) - then Tidy just uses that one."""
    new = Path(os.path.expanduser(new_dir))
    if new.name.lower() == RULES_NAME:
        new = new.parent
    old_dir, old = rules_dir(), rules_path()
    if os.path.normcase(str(new.resolve())) == os.path.normcase(str(old_dir.resolve())):
        return {"status": "already there", "file": str(old)}
    new.mkdir(parents=True, exist_ok=True)
    target = new / RULES_NAME
    if target.exists():
        result = {"status": "using the rulebook already in that folder", "file": str(target),
                  "note": "This PC's old rulebook was left where it was, unchanged."}
    else:
        load()   # make sure there is one to copy (and old notes are moved in)
        shutil.copy2(old, target)
        if (old_dir / "history").is_dir():
            shutil.copytree(old_dir / "history", new / "history", dirs_exist_ok=True)
        result = {"status": "moved", "file": str(target),
                  "note": f"The old copy stays at {old} as a backup."}
    s = load_settings()
    s["rules_dir"] = str(new)
    save_settings(s)
    return result
