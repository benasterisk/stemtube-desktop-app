#!/usr/bin/env python3
"""
Generate the auto-updater manifest from a git diff between two commits.

The manifest is NEVER hand-maintained: this script derives everything from git.
Run it from inside the repo working tree.

    python tools/gen_manifest.py <base_commit> <target_commit> [--out update/manifest.json]

What it produces (see core/updater.py for the consuming contract):
  - edition            : read from edition.py at the target commit
  - min_engine_version : the updater-engine contract version this manifest needs
  - base_commit/target_commit
  - files[]            : name-status diff (A/M/D/R), each with the RAW-BYTES
                         sha256 (git show <target>:<path> | sha256, NOT the git
                         blob id) and a raw.githubusercontent URL keyed by the
                         target commit
  - pip_installs[]     : pure-Python deps ADDED between base and target, computed
                         from the diff of update/deps.json (never from shell)
  - restart_required   : true if any .py/core/routes/templates/external touched,
                         or if pip_installs is non-empty
  - notes[]            : what the update brings, in words: the entries of
                         static/update-notes.json at the target commit. That
                         file is written by hand at each delivery and shipped
                         with the code; the app shows its new entries after the
                         update (core/updater.py: load_notes). A manifest that
                         replaces another one must come with a new entry, or
                         with --no-notes for an update nobody will notice.

Only files under the app's runtime tree are patchable; build-only paths are
excluded (see EXCLUDE_PREFIXES).
"""

import argparse
import hashlib
import json
import subprocess
import sys
from urllib.parse import quote

# Repo → raw URL base. Filled from `git remote get-url origin` if not overridden.
RAW_BASE_FALLBACK = {
    "standard": "https://raw.githubusercontent.com/benasterisk/stemtube-desktop-app",
    "friend":   "https://raw.githubusercontent.com/benasterisk/stemtube-desktop-friend",
}

MIN_ENGINE_VERSION = 1

# What the updates bring, in words (see the module docstring).
NOTES_PATH = "static/update-notes.json"

# Paths that must NEVER be hot-patched (build-only, native, or the AppImage/Tauri
# shell). A change to any of these means a full release, not an update.
EXCLUDE_PREFIXES = (
    ".github/", "src-tauri/", "linux-installer/", "external/BTC-ISMIR19/assets",
    "dist/", "build/", "tools/", "update/",
)
EXCLUDE_EXACT = (
    "install.sh", "setup_desktop.py", "setup_dependencies.py", "build_windows.py",
    "build_tauri.py", "nuitka_build.py", "installer.iss", "installer_tauri.iss",
    "stemtube-backend.spec", "stemtube-linux-launcher.sh",
    "package.json", "package-lock.json",
)

# Documentation and repo metadata: never read at run time, so shipping them
# would cost testers bandwidth and muddy the update diff for no effect.
# .bat: developer launchers. They must never reach an installed app, and their
# names contain spaces, which also produced an unusable raw URL.
EXCLUDE_SUFFIXES = (".md", ".txt", ".gitignore", ".gitattributes", ".bat")

# A touched file forces a restart if it is executable-imported code.
RESTART_PREFIXES = ("core/", "routes/", "external/", "templates/")
RESTART_EXACT = ("app.py", "launcher.py", "extensions.py", "edition.py", "mobile_routes.py")


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def git_bytes(*args):
    return subprocess.check_output(["git", *args])


def repo_raw_base(edition):
    try:
        url = git("remote", "get-url", "origin")
        # normalize git@github.com:owner/repo.git  or https://github.com/owner/repo.git
        url = url.replace("git@github.com:", "https://github.com/")
        if url.endswith(".git"):
            url = url[:-4]
        return url.replace("github.com", "raw.githubusercontent.com")
    except Exception:
        return RAW_BASE_FALLBACK.get(edition, RAW_BASE_FALLBACK["standard"])


def edition_at(commit):
    try:
        content = git("show", f"{commit}:edition.py")
        for line in content.splitlines():
            line = line.strip()
            if line.startswith("EDITION") and "=" in line:
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return "standard"


def is_excluded(path):
    if path.endswith(EXCLUDE_SUFFIXES):
        return True
    if path in EXCLUDE_EXACT:
        return True
    return any(path.startswith(p) for p in EXCLUDE_PREFIXES)


def forces_restart(path):
    if path in RESTART_EXACT:
        return True
    if path.endswith(".py"):
        return True
    return any(path.startswith(p) for p in RESTART_PREFIXES)


def sha256_at(commit, path):
    return hashlib.sha256(git_bytes("show", f"{commit}:{path}")).hexdigest()


def deps_at(commit):
    """Return the set of pure pip deps declared in update/deps.json at a commit."""
    try:
        data = json.loads(git("show", f"{commit}:update/deps.json"))
        return set(data.get("pip_pure", []))
    except Exception:
        return set()


def notes_at(commit):
    """Entries of the notes file at a commit, newest first; [] when it has none.

    Read as UTF-8 bytes: the entries carry accents, and git's text output would
    be decoded with the console code page on Windows.
    """
    try:
        # stderr silenced: a commit from before the notes existed is expected.
        raw = subprocess.check_output(["git", "show", f"{commit}:{NOTES_PATH}"],
                                      stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        return []
    entries = json.loads(raw.decode("utf-8")).get("notes") or []
    previous = None
    for entry in entries:
        ident = entry.get("id")
        if not isinstance(ident, int) or (previous is not None and ident >= previous):
            sys.exit(f"{NOTES_PATH}: entries need a whole-number 'id', newest "
                     f"first (found {ident!r} after {previous!r})")
        previous = ident
        if not entry.get("date"):
            sys.exit(f"{NOTES_PATH}: entry {ident} has no 'date'")
        texts = [entry.get(lang) for lang in ("fr", "en") if entry.get(lang)]
        if not texts:
            sys.exit(f"{NOTES_PATH}: entry {ident} has neither 'fr' nor 'en'")
        for text in texts:
            if not text.get("title") or not text.get("items"):
                sys.exit(f"{NOTES_PATH}: entry {ident} needs a 'title' and 'items'")
    return entries


def replaced_target(out_path):
    """Target commit of the manifest about to be overwritten, or None."""
    try:
        with open(out_path, "r", encoding="utf-8") as f:
            return json.load(f).get("target_commit") or None
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base_commit")
    ap.add_argument("target_commit")
    ap.add_argument("--out", default="update/manifest.json")
    ap.add_argument(
        "--also-from", action="append", default=[], metavar="COMMIT",
        help="Another commit this manifest can upgrade from — normally the "
             "target of a manifest already published. Repeatable. Without it, "
             "installs that took the previous update are stranded: their "
             "recorded commit is that previous target, not this base.")
    ap.add_argument(
        "--no-notes", action="store_true",
        help=f"Publish without a new entry in {NOTES_PATH}. Only for an update "
             "the user cannot notice; otherwise write what it brings.")
    args = ap.parse_args()
    try:
        # The notes are printed back below: a console that cannot show one of
        # their characters must not stop the manifest from being written. Piped
        # output is UTF-8, so the accents survive a capture.
        if sys.stdout.isatty():
            sys.stdout.reconfigure(errors="replace")
        else:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    base = git("rev-parse", "--short=7", args.base_commit)
    target = git("rev-parse", "--short=7", args.target_commit)
    also_from = []
    for extra in args.also_from:
        h = git("rev-parse", "--short=7", extra)
        if h != base and h not in also_from:
            also_from.append(h)
    edition = edition_at(args.target_commit)
    raw_base = repo_raw_base(edition)

    # name-status diff: e.g. "M\tstatic/js/poc/audio.js"
    diff = git("diff", "--name-status", args.base_commit, args.target_commit)
    files = []
    any_restart = False
    for line in diff.splitlines():
        parts = line.split("\t")
        code = parts[0]
        status = code[0]  # A/M/D/R/C…
        # rename lines: "R100\told\tnew" → take the new path
        path = parts[-1]
        if is_excluded(path):
            continue
        entry = {"path": path, "status": status}
        if status != "D":
            entry["sha256"] = sha256_at(args.target_commit, path)
            # quote the path: a space (or any reserved char) in a filename
            # otherwise yields a URL urllib refuses with "URL can't contain
            # control characters". "/" stays a separator.
            entry["url"] = f"{raw_base}/{target}/{quote(path)}"
        files.append(entry)
        if forces_restart(path):
            any_restart = True

    # new pure pip deps between base and target
    added_deps = sorted(deps_at(args.target_commit) - deps_at(args.base_commit))

    # What the update brings, in words. A manifest that replaces another one
    # delivers something: it must say what, in a new entry.
    notes = notes_at(args.target_commit)
    before = replaced_target(args.out)
    already_told = 0
    if before and before != target:
        try:
            earlier = notes_at(before)
            already_told = earlier[0]["id"] if earlier else 0
        except subprocess.CalledProcessError:
            already_told = 0
    new_notes = [n for n in notes if n["id"] > already_told]
    if before and before != target and not new_notes and not args.no_notes:
        sys.exit(f"No new entry in {NOTES_PATH} since {before}: write what this "
                 f"update brings (newest first, next id), commit it, then run "
                 f"this again. For an update nobody will notice: --no-notes.")

    manifest = {
        "edition": edition,
        "min_engine_version": MIN_ENGINE_VERSION,
        "base_commit": base,
        "also_from": also_from,
        "target_commit": target,
        "restart_required": bool(any_restart or added_deps),
        "files": files,
        "pip_installs": added_deps,
        "notes": notes,
    }

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")

    accepted = " or ".join([base] + also_from)
    print(f"Wrote {args.out}: {len(files)} file(s), {len(added_deps)} new dep(s), "
          f"{accepted} -> {target}, restart={manifest['restart_required']}")
    if added_deps:
        print(f"  new deps: {added_deps}")
    for e in files:
        print(f"  {e['status']}  {e['path']}")
    if before == target:
        print("Same target as the manifest replaced: notes unchanged.")
    elif new_notes:
        print("What users will read after this update:")
        for n in new_notes:
            text = n.get("fr") or n.get("en")
            print(f"  [{n['id']}] {n['date']}  {text['title']}")
            for item in text["items"]:
                print(f"       - {item}")
    else:
        print("No note for the user in this update (--no-notes).")


if __name__ == "__main__":
    sys.exit(main())
