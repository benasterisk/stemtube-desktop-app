"""
StemTube in-app auto-updater.

Injected into an installed app by the one-shot patcher and called once at
startup (see the seam in app.py, right after the demucs sub-process guard and
before the Flask app is built). It reads a per-edition version manifest from
GitHub, downloads only the changed files, verifies each against its sha256,
applies them atomically into the *persistent* backend tree, installs any new
pure-Python pip deps into the bundled interpreter, records the new version and
offers a restart.

Design constraints (see SPEC_AUTO_UPDATER_StemTube.md):
  * The install is NOT a git checkout, so the locally-applied commit is tracked
    in USER_DATA_DIR/updater_state.json — never read from the tree.
  * The code tree to patch is the directory that CONTAINS this file's parent
    (…/<backend>/core/updater.py -> backend root = parent of core/). It is NOT
    USER_DATA_DIR (writing there would be a silent no-op).
  * Everything is staged and sha256-verified before a single file is touched;
    a failure aborts without partial application.
  * Never runs during a demucs sub-process invocation, and never twice per
    process (env sentinel), mirroring the existing GPU-restart guard.
  * What an update brings is told in words: static/update-notes.json, written
    by hand at each delivery and shipped like any other file, so an install
    always holds the notes of the code it runs. The entries the user has not
    read yet are announced once after the restart (load_notes, _unseen_notes,
    mark_notes_seen; state key notes_seen).

macOS (packaged app, see macos-installer/): same mechanism, its own manifest
(update/manifest-macos.json). The engine the app downloads carries a stamp,
<engine>/stemtube-engine.json, beside the code tree <engine>/app/: it names the
commit the engine was built from, which is the starting point of the first
update. There the state file lives in the engine folder, not in USER_DATA_DIR:
when the app replaces the whole engine, the recorded commit goes with it. A
macOS git checkout has no stamp and is never patched (update with git pull).

This module has NO third-party dependencies (stdlib only) so it can run before
the app's environment is fully set up.
"""

import os
import sys
import json
import hashlib
import tempfile
import time
import urllib.request
import urllib.error

# ── constants ──────────────────────────────────────────────────────────────

# Bump when the manifest contract changes in a backward-incompatible way; an
# older updater refuses a manifest whose min_engine_version exceeds this.
UPDATER_ENGINE_VERSION = 1

# Manifest location per edition. The manifest lives on the release branch of the
# matching repo (public), fetched raw. Keyed by EDITION (see edition.py).
_MANIFEST_URLS = {
    "standard": "https://raw.githubusercontent.com/benasterisk/stemtube-desktop-app/main/update/manifest.json",
    "friend":   "https://raw.githubusercontent.com/benasterisk/stemtube-desktop-friend/main/update/manifest.json",
}

# macOS has its own manifest: its code lives on the macos-variant branch and its
# engine is a different build. When that branch lands on main, publish one last
# manifest here whose core/updater.py points at the new location.
_MACOS_MANIFEST_URLS = {
    "standard": "https://raw.githubusercontent.com/benasterisk/stemtube-desktop-app/macos-variant/update/manifest-macos.json",
}

# Testing only: read the manifest from another address (a local server).
_MANIFEST_URL_ENV = "STEMTUBE_UPDATE_MANIFEST_URL"

# What the updates brought, in words, newest first. Lives in the patched tree.
_NOTES_FILE = ("static", "update-notes.json")
_NOTES_LISTED = 5   # how many entries the Settings panel lists

_ENV_SENTINEL = "_STEMTUBE_UPDATE_DONE"
_HTTP_TIMEOUT = 15
_DAILY_SECONDS = 24 * 60 * 60


# ── small helpers ──────────────────────────────────────────────────────────

def _backend_root():
    """Absolute path of the backend code tree (the dir that holds core/, app.py…).

    updater.py lives at <backend>/core/updater.py -> backend root = parent of core/.
    Resolved from __file__, NEVER from config.USER_DATA_DIR.
    """
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _edition():
    try:
        import edition
        return getattr(edition, "EDITION", "standard")
    except Exception:
        return "standard"


def _engine_info():
    """macOS packaged engine: the stamp its build left beside the code tree.

    <engine>/stemtube-engine.json, with <engine>/app/ the backend root (see
    macos-installer/build-engine.sh). Returns the dict (commit, commit_time,
    generation…) or None: a git checkout, Windows and Linux have no stamp.
    """
    if sys.platform != "darwin":
        return None
    try:
        path = os.path.join(os.path.dirname(_backend_root()), "stemtube-engine.json")
        with open(path, "r", encoding="utf-8") as f:
            info = json.load(f)
        return info if isinstance(info, dict) and info.get("commit") else None
    except Exception:
        return None


def _manifest_url(edition):
    override = os.environ.get(_MANIFEST_URL_ENV)
    if override:
        return override
    if sys.platform == "darwin":
        return _MACOS_MANIFEST_URLS.get(edition)
    return _MANIFEST_URLS.get(edition)


def _state_path():
    """Where the applied commit + last-check live.

    USER_DATA_DIR/updater_state.json — except in a macOS packaged engine, where
    it sits in the engine folder: the state describes that engine's code tree
    and must disappear with it when the app installs another engine.
    """
    if _engine_info() is not None:
        return os.path.join(os.path.dirname(_backend_root()), "updater_state.json")
    try:
        from core.config import USER_DATA_DIR
        base = USER_DATA_DIR
    except Exception:
        base = os.path.join(os.path.expanduser("~"), ".stemtube-desktop")
    try:
        os.makedirs(base, exist_ok=True)
    except OSError:
        pass
    return os.path.join(base, "updater_state.json")


def _load_state():
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(state):
    try:
        tmp = _state_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp, _state_path())
    except OSError as e:
        _log(f"could not persist updater state: {e}")


def _local_commit(state):
    """The commit currently applied on this machine.

    First run has no recorded commit; fall back to the baseline stamped by the
    patcher (state['base_commit']) or, failing that, APP_VERSION-as-marker.
    """
    if state.get("applied_commit"):
        return state["applied_commit"]
    if state.get("base_commit"):
        return state["base_commit"]
    engine = _engine_info()
    if engine:
        return engine["commit"]  # macOS: the commit the engine was built from
    return None


def load_notes():
    """What the recent updates brought, newest first; [] when there is none.

    Each entry: {"id": whole number, "date": "YYYY-MM-DD", "fr": {"title",
    "items": [...]}, "en": {...}}. The file comes with the code, so this is
    always the list for the version on disk - also right after an update was
    applied and before the restart.
    """
    try:
        with open(os.path.join(_backend_root(), *_NOTES_FILE), "r", encoding="utf-8") as f:
            entries = json.load(f).get("notes") or []
        good = [e for e in entries
                if isinstance(e, dict) and isinstance(e.get("id"), int)]
        good.sort(key=lambda e: e["id"], reverse=True)
        return good
    except Exception:
        return []


def _unseen_notes(state, notes):
    """The entries this user has not been shown yet."""
    seen = state.get("notes_seen")
    if isinstance(seen, int):
        return [e for e in notes if e["id"] > seen]
    # Nothing recorded yet. An install that took an update is shown the recent
    # entries once: the update that brought the notes was applied by an updater
    # that knew nothing of them. A fresh install has nothing to announce.
    return notes[:_NOTES_LISTED] if state.get("applied_commit") else []


def mark_notes_seen():
    """The user closed the "what's new" window: do not show these again."""
    state = _load_state()
    notes = load_notes()
    state["notes_seen"] = notes[0]["id"] if notes else 0
    _save_state(state)


def _log(msg):
    # Deliberately print (captured by the app's stdout logging); avoids importing
    # the logging stack before it is configured.
    print(f"[UPDATER] {msg}")


def _status_path():
    """USER_DATA_DIR/updater_status.json — live progress, polled by the launcher's
    Tkinter window so the user sees what the updater is doing at startup."""
    try:
        from core.config import USER_DATA_DIR
        base = USER_DATA_DIR
    except Exception:
        base = os.path.join(os.path.expanduser("~"), ".stemtube-desktop")
    return os.path.join(base, "updater_status.json")


def _progress(phase, message, percent=None, extra=None):
    """Publish the current update phase for the launcher UI.

    phase: one of 'checking' | 'up_to_date' | 'downloading' | 'installing_deps'
           | 'applying' | 'done' | 'error'
    percent: 0..100 or None (indeterminate).
    """
    payload = {"phase": phase, "message": message, "percent": percent,
               "ts": _now()}
    if extra:
        payload.update(extra)
    try:
        p = _status_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(tmp, p)
    except Exception:
        pass


def _now():
    try:
        return time.time()
    except Exception:
        return 0


def _http_get(url, binary=False):
    req = urllib.request.Request(url, headers={"User-Agent": "StemTube-Updater"})
    with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as r:
        data = r.read()
    return data if binary else data.decode("utf-8")


def _sha256(data_bytes):
    return hashlib.sha256(data_bytes).hexdigest()


def _bundled_python():
    """Path to the interpreter that owns the app's site-packages, for pip installs.

    On Windows the Tauri backend runs from a real venv; on Linux from the
    persistent extracted AppDir's usr/python. In both cases sys.executable is
    that interpreter when the app is running normally.
    """
    return sys.executable


# ── the entry point called from app.py ─────────────────────────────────────

def get_status():
    """Read-only snapshot for the Settings panel. Never touches the network.

    Returns the installed commit, when we last checked, and whatever phase the
    last run published — enough to tell the user where they stand without
    starting anything.
    """
    state = _load_state()
    last = state.get("last_check_ts") or 0
    info = {
        "edition": _edition(),
        "installed_commit": _local_commit(state),
        "last_check_ts": last or None,
        "auto_check": True,
        "platform": ("windows" if os.name == "nt"
                     else "macos" if sys.platform == "darwin" else "linux"),
    }
    try:
        from core.config import get_setting
        info["auto_check"] = get_setting("auto_check_updates", True) is not False
    except Exception:
        pass
    # What the updates brought: the latest entries, and those not read yet.
    notes = load_notes()
    info["notes"] = notes[:_NOTES_LISTED]
    info["unseen_notes"] = _unseen_notes(state, notes)
    # The last run's phase/message, if it left one behind.
    try:
        with open(_status_path(), "r", encoding="utf-8") as f:
            st = json.load(f)
        info["last_phase"] = st.get("phase")
        info["last_message"] = st.get("message")
    except Exception:
        info["last_phase"] = None
        info["last_message"] = None
    return info


def check_and_apply(force=False):
    """Run one update check. Safe to call unconditionally at startup.

    force=True is the Settings panel's "Check now": it skips the once-per-run
    sentinel, the daily throttle and the auto_check_updates preference, because
    the user asked explicitly. The demucs guard always holds — patching files
    underneath a running separation would be unsafe.
    """
    # 0. guards — never during a demucs child, never twice, honor the setting
    if "--demucs-separate" in sys.argv:
        return
    if sys.platform == "darwin" and _engine_info() is None:
        # A macOS git checkout (setup_desktop.py + launcher.py) is the
        # developer's working tree: with no recorded commit it would "trust the
        # manifest" and have its files overwritten at the first launch. Only
        # the packaged engine, which knows the commit it was built from, is
        # patched. A checkout is updated with `git pull`.
        _log("macOS: running from a git checkout — in-app updater off (update with git pull)")
        if force:
            _progress("up_to_date",
                      "This copy runs from source — update it with: git pull", 100)
        return
    if not force:
        if os.environ.get(_ENV_SENTINEL) == "1":
            return
        try:
            from core.config import get_setting
            if get_setting("auto_check_updates", True) is False:
                return
        except Exception:
            pass  # setting unavailable -> default to checking

    os.environ[_ENV_SENTINEL] = "1"

    # Drop any status left by an earlier run. Without this a stale "error" was
    # re-read by the Settings panel and shown as if it were this run's result —
    # a refusal message survived a successful update.
    if force:
        try:
            os.remove(_status_path())
        except Exception:
            pass

    state = _load_state()

    # daily throttle: skip the network round-trip if we checked < 24h ago
    now = time.time()
    if not force:
        last = state.get("last_check_ts", 0)
        try:
            if last and (now - last) < _DAILY_SECONDS:
                return
        except Exception:
            now = None

    try:
        _run(state, now)
    except urllib.error.URLError as e:
        _log(f"offline or unreachable, skipping update check: {e}")
        _progress("error", "Offline — couldn't check for updates.", None)
    except Exception as e:
        _log(f"update check failed (non-fatal): {e}")
        _progress("error", f"Update check failed: {e}", None)


def _run(state, now):
    edition = _edition()
    url = _manifest_url(edition)
    if not url:
        _log(f"no manifest URL for edition '{edition}', skipping")
        return

    _progress("checking", "Checking for updates…", None)
    manifest = json.loads(_http_get(url))

    # record that we checked (even if nothing to do) to honor the daily throttle
    if now is not None:
        state["last_check_ts"] = now
        _save_state(state)

    # ── contract & base guards ──────────────────────────────────────────────
    min_engine = int(manifest.get("min_engine_version", 1))
    if min_engine > UPDATER_ENGINE_VERSION:
        _log(f"manifest needs a newer updater (min_engine_version={min_engine} > "
             f"{UPDATER_ENGINE_VERSION}); a full reinstall is required. Skipping.")
        return

    target = manifest.get("target_commit")
    local = _local_commit(state)

    # Accepted starting points. A manifest carries `base_commit` (the engines it
    # was built against) and may list further `also_from` commits — earlier
    # targets that this manifest can still upgrade. Without that, publishing a
    # second manifest stranded everyone who took the first: their recorded
    # commit was the previous target, which no longer equalled the single base.
    bases = []
    if manifest.get("base_commit"):
        bases.append(manifest["base_commit"])
    for extra in (manifest.get("also_from") or []):
        if extra and extra not in bases:
            bases.append(extra)

    if not target:
        _log("manifest has no target_commit; skipping")
        return

    if local == target:
        _progress("up_to_date", "StemTube is up to date.", 100)
        return  # already up to date

    # macOS: an engine built from a commit at least as recent as the manifest's
    # target has nothing to take from it — the manifest simply was not
    # regenerated since that engine was published. Without this, such an engine
    # (its commit is in no base list yet) was told to reinstall.
    engine = _engine_info()
    if engine and not state.get("applied_commit"):
        try:
            built_from = int(engine.get("commit_time") or 0)
            published = int(manifest.get("target_time") or 0)
        except (TypeError, ValueError):
            built_from = published = 0
        if published and built_from >= published:
            _log(f"engine {local} is at least as recent as the manifest target {target}")
            _progress("up_to_date", "StemTube is up to date.", 100)
            return

    # A partial patch is only safe if we recognise where the install stands.
    # First-run installs have no recorded commit: accept and trust the manifest
    # (the patcher should have stamped it, but we allow bootstrap).
    if local is not None and bases and local not in bases:
        # Surface this: _log() is a bare print(), invisible under a detached
        # GUI launch, so a refused patch used to look exactly like an updater
        # that never ran. Emit an "error" phase too — the launcher pops its
        # progress window for that phase and shows the message.
        expected = " or ".join(bases)
        msg = (f"Update skipped: this install reports commit {local}, but the "
               f"update expects {expected}. Reinstall StemTube to get the "
               f"latest version.")
        _log(f"local commit {local} not in accepted bases {bases}; refusing "
             f"partial patch. A full reinstall is recommended.")
        _progress("error", msg, None,
                  {"reason": "base_mismatch", "local": local,
                   "base": bases[0], "accepted": bases, "target": target})
        return

    files = manifest.get("files", [])
    pip_installs = manifest.get("pip_installs", [])
    restart_required = bool(manifest.get("restart_required", True))

    if not files and not pip_installs:
        # nothing but a version bump
        state["applied_commit"] = target
        _save_state(state)
        _progress("up_to_date", "StemTube is up to date.", 100)
        return

    root = _backend_root()
    _log(f"update available: {local or '(fresh)'} -> {target} "
         f"({len(files)} file(s), {len(pip_installs)} dep(s))")

    # A fresh install has never announced anything, and the notes it came with
    # are not news: mark them as read before the files change, so that only the
    # entries this update adds are announced. Saved with the new commit, i.e.
    # only if the update goes through. (An install that already took an update
    # and has no mark still owes the user its recent entries: leave it.)
    if not isinstance(state.get("notes_seen"), int) and not state.get("applied_commit"):
        held = load_notes()
        state["notes_seen"] = held[0]["id"] if held else 0

    # ── 1. download + verify EVERYTHING into a staging dir before touching root
    staging = tempfile.mkdtemp(prefix="stemtube-update-")
    staged = []  # (rel_path, staged_abs_path, status)
    try:
        # total work units = files to download + deps to install (rough but even)
        total_units = max(1, len([f for f in files if f.get("status") != "D"]) + len(pip_installs))
        done_units = 0
        for f in files:
            path = f["path"]
            status = f.get("status", "M")
            if status == "D":
                staged.append((path, None, "D"))
                continue
            pct = int(done_units * 100 / total_units)
            _progress("downloading", f"Downloading {os.path.basename(path)}…", pct,
                      {"file": path})
            data = _http_get(f["url"], binary=True)
            got = _sha256(data)
            want = f.get("sha256", "")
            if want and got != want:
                raise RuntimeError(f"sha256 mismatch for {path}: got {got}, want {want}")
            dest = os.path.join(staging, path.replace("/", os.sep))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as out:
                out.write(data)
            staged.append((path, dest, status))
            done_units += 1

        # ── 2. apply atomically into the backend tree, keeping .bak for rollback
        _progress("applying", "Applying update…", 90)
        backups = []  # (target_abs, backup_abs_or_None)
        try:
            for rel, src, status in staged:
                tgt = os.path.join(root, rel.replace("/", os.sep))
                os.makedirs(os.path.dirname(tgt), exist_ok=True)
                # backup existing file for rollback
                bak = None
                if os.path.exists(tgt):
                    bak = tgt + ".stupd.bak"
                    _replace(tgt, bak)
                backups.append((tgt, bak))
                if status == "D":
                    pass  # already moved aside to .bak (i.e. removed)
                else:
                    _replace(src, tgt)

            # ── 3. pip install new pure-Python deps into the bundled interpreter
            if pip_installs:
                _progress("installing_deps",
                          f"Installing components ({', '.join(pip_installs)})…", 95)
                _pip_install(pip_installs)

        except Exception as e:
            _log(f"apply failed ({e}); rolling back")
            _rollback(backups)
            raise

        # ── 4. success: drop backups, mark version
        for tgt, bak in backups:
            if bak and os.path.exists(bak):
                try:
                    os.remove(bak)
                except OSError:
                    pass
        state["applied_commit"] = target
        _save_state(state)
        _log(f"update applied: now at {target}")
        _progress("done", "Update installed.", 100,
                  {"restart": bool(restart_required or pip_installs)})

        # ── 5. restart to load new code
        if restart_required or pip_installs:
            _restart()

    finally:
        _rmtree(staging)


def _replace(src, dst):
    """Atomic-ish move src->dst across the same filesystem (staging is in TMP; if
    that is a different device, fall back to copy+replace)."""
    try:
        os.replace(src, dst)
    except OSError:
        import shutil
        shutil.copy2(src, dst)
        try:
            os.remove(src)
        except OSError:
            pass


def _rollback(backups):
    for tgt, bak in backups:
        try:
            if bak and os.path.exists(bak):
                os.replace(bak, tgt)  # restore original
            elif os.path.exists(tgt) and bak is None:
                # file was newly created by us and has no backup -> remove it
                os.remove(tgt)
        except OSError:
            pass


def _pip_install(deps):
    import subprocess
    py = _bundled_python()
    _log(f"installing deps into {py}: {deps}")
    proc = subprocess.run(
        [py, "-m", "pip", "install", "--no-input", *deps],
        capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pip install failed: {proc.stderr[-500:]}")


# Set True when an applied update needs a process restart. The launcher checks
# this after check_and_apply() returns and performs the restart from the MAIN
# thread (doing os.execv from the updater's worker thread crashes Tkinter:
# "Tcl_AsyncDelete: async handler deleted by the wrong thread").
RESTART_REQUESTED = False


def restart_now():
    """Restart the process to load the new code. MUST be called from the main
    thread (the launcher does this after closing its progress window)."""
    _log("restarting to apply update…")
    if os.name == "nt":
        # Windows has no real exec(): os.execv re-serialises argv into a command
        # line, and an unquoted space splits it. The default install path is
        # "%LOCALAPPDATA%\StemTube Desktop\...", so execv there relaunches a
        # truncated path and dies with "can't open file". subprocess takes an
        # argument LIST and quotes each item itself, so spaces survive.
        try:
            import subprocess
            subprocess.Popen([sys.executable] + sys.argv, close_fds=False)
            os._exit(0)          # leave at once; the child owns the app now
        except Exception as e:
            _log(f"restart failed ({e}); the update will take effect on next launch")
        return
    try:
        # exec replaces the process without flushing Python's buffers: what the
        # updater printed so far would vanish from the log.
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:
                pass
        os.execv(sys.executable, [sys.executable] + sys.argv)
    except Exception as e:
        _log(f"restart failed ({e}); the update will take effect on next launch")


def _restart():
    # Don't execv here — we may be on a worker thread with a Tk loop running.
    # Just request it; the launcher restarts from the main thread. If the app was
    # started directly (python app.py, no launcher), fall back to execv here since
    # there is no Tk loop to corrupt and no one else will do it.
    global RESTART_REQUESTED
    RESTART_REQUESTED = True
    if os.environ.get('_STEMTUBE_LAUNCHER') != '1':
        restart_now()


def _rmtree(path):
    try:
        import shutil
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass
