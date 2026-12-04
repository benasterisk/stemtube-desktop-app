#!/usr/bin/env python3
"""
Generate the auto-updater manifest from a git diff between two commits.

The manifest is NEVER hand-maintained: this script derives everything from git.
Run it from inside the repo working tree.

    python tools/gen_manifest.py <base_commit> <target_commit> [--out update/manifest.json]

macOS has its own manifest (its engine is built from the macos-variant branch;
<base_commit> is the commit of the oldest engine still in use, see
macos-installer/README.md):

    python tools/gen_manifest.py <engine_commit> HEAD \
        --out update/manifest-macos.json --keep-also-from \
        --engine-index update/engine-macos.json

What it produces (see core/updater.py for the consuming contract):
  - edition            : read from edition.py at the target commit
  - min_engine_version : the updater-engine contract version this manifest needs
  - base_commit/target_commit
  - target_time        : commit date of the target (unix time); lets a macOS
                         engine built after it know it is not behind
  - files[]            : name-status diff (A/M/D/R), each with the RAW-BYTES
                         sha256 (git show <target>:<path> | sha256, NOT the git
                         blob id) and a raw.githubusercontent URL keyed by the
                         target commit
  - pip_installs[]     : pure-Python deps ADDED between base and target, computed
                         from the diff of update/deps.json (never from shell)
  - restart_required   : true if any .py/core/routes/templates/external touched,
                         or if pip_installs is non-empty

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

# Paths that must NEVER be hot-patched (build-only, native, or the AppImage/Tauri
# shell). A change to any of these means a full release, not an update.
EXCLUDE_PREFIXES = (
    ".github/", "src-tauri/", "linux-installer/", "macos-installer/",
    "external/BTC-ISMIR19/assets",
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
# .command: the macOS developer launcher, same reasons.
EXCLUDE_SUFFIXES = (".md", ".txt", ".gitignore", ".gitattributes", ".bat", ".command")

# A touched file forces a restart if it is executable-imported code.
RESTART_PREFIXES = ("core/", "routes/", "external/", "templates/")
RESTART_EXACT = ("app.py", "launcher.py", "extensions.py", "edition.py", "mobile_routes.py")


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def git_bytes(*args):
    return subprocess.check_output(["git", *args])


def is_ancestor(older, newer):
    """True when commit `older` is `newer` or one of its ancestors."""
    return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer],
                          capture_output=True).returncode == 0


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
        "--keep-also-from", action="store_true",
        help="Also accept every starting point of the manifest being replaced "
             "(the --out file as it is now): its base, its also_from list and "
             "its target. Saves repeating --also-from for each earlier update.")
    ap.add_argument(
        "--engine-index", default=None, metavar="FILE",
        help="macOS: the engine index (update/engine-macos.json). Every engine "
             "it lists is checked against this manifest through its 'commit': "
             "one built between base and target becomes a starting point, one "
             "built before the base is an error (it could never be updated).")
    ap.add_argument(
        "--raw-base", default=None, metavar="URL",
        help="Download files from URL/<commit>/<path> instead of "
             "raw.githubusercontent.com (testing against a local server).")
    args = ap.parse_args()

    base = git("rev-parse", "--short=7", args.base_commit)
    target = git("rev-parse", "--short=7", args.target_commit)
    also_from = []
    for extra in args.also_from:
        h = git("rev-parse", "--short=7", extra)
        if h != base and h not in also_from:
            also_from.append(h)
    if args.keep_also_from:
        try:
            with open(args.out, "r", encoding="utf-8") as f:
                previous = json.load(f)
        except (OSError, ValueError):
            previous = {}
        for h in ([previous.get("base_commit")] + list(previous.get("also_from") or [])
                  + [previous.get("target_commit")]):
            if not h or h == base or h == target or h in also_from:
                continue
            # Only a commit BETWEEN this base and this target is a safe starting
            # point: the files listed are the base..target diff, which covers
            # everything such an install is missing. An older commit is not.
            if is_ancestor(args.base_commit, h) and is_ancestor(h, args.target_commit):
                also_from.append(h)
            else:
                print(f"  not carried over (not between base and target): {h}")
    if args.engine_index:
        # The published engines are the installs that exist: each one must be
        # able to start from this manifest. Nobody has to remember which commit
        # each architecture's engine was built from — the index says it.
        with open(args.engine_index, "r", encoding="utf-8") as f:
            engines = json.load(f).get("engines") or {}
        for arch, entry in sorted(engines.items()):
            commit = (entry or {}).get("commit")
            if not commit:
                sys.exit(f"{args.engine_index}: the {arch} engine has no 'commit' "
                         f"(printed by build-engine.sh, also in stemtube-engine.json)")
            try:
                h = git("rev-parse", "--short=7", f"{commit}^{{commit}}")
            except subprocess.CalledProcessError:
                sys.exit(f"{arch} engine: commit {commit} is not in this checkout "
                         f"(git fetch?)")
            if h == base or h == target or h in also_from:
                continue
            if is_ancestor(args.base_commit, h) and is_ancestor(h, args.target_commit):
                also_from.append(h)
                print(f"  {arch} engine ({h}) added as a starting point")
            elif is_ancestor(args.target_commit, h):
                # Built after this target: it already has every file listed here
                # and reports "up to date" by itself (commit_time >= target_time).
                print(f"  {arch} engine ({h}) is newer than the target: nothing to do")
            else:
                sys.exit(f"{arch} engine was built from {h}, which is older than "
                         f"the base {base} (or on another branch): its installs "
                         f"could never be updated. Use the oldest engine's commit "
                         f"as <base_commit>.")
    edition = edition_at(args.target_commit)
    raw_base = (args.raw_base or repo_raw_base(edition)).rstrip("/")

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

    manifest = {
        "edition": edition,
        "min_engine_version": MIN_ENGINE_VERSION,
        "base_commit": base,
        "also_from": also_from,
        "target_commit": target,
        "target_time": int(git("show", "-s", "--format=%ct", args.target_commit)),
        "restart_required": bool(any_restart or added_deps),
        "files": files,
        "pip_installs": added_deps,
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


if __name__ == "__main__":
    sys.exit(main())
