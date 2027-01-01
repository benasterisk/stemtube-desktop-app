# StemTube — macOS installer

The macOS distribution mirrors the Windows and Linux model: the user installs a
**small app** that contains no AI engine, and the app downloads the
self-contained engine that matches the Mac on its first launch.

| | Windows | Linux | macOS |
|---|---|---|---|
| What the user installs | `.exe` (Tauri shell) | `.deb` (launcher script) | **`StemTube-Desktop-macOS.dmg`** (native app, ~300 KB) |
| Engine it downloads | backend zip, CPU or GPU | AppImage, CPU or GPU | **`StemTube-engine-macos-<arch>.tar.gz`**, Intel or Apple Silicon |
| File-level updates | `update/manifest.json` | `update/manifest.json` | **`update/manifest-macos.json`** |

## What users do

1. Download **`StemTube-Desktop-macOS.dmg`** (one file for every Mac), open it,
   drag **StemTube Desktop** onto **Applications**.
2. Open it. The first launch shows a progress window: it downloads the engine
   (about 470 MB on Intel), checks its sha256, unpacks it, starts StemTube and
   opens the default browser on `http://127.0.0.1:5011`.
3. The small window stays as the control surface — *Open in browser*,
   *Quit StemTube*. Closing it stops the engine.

Nothing else to install: no Python, no Homebrew, no ffmpeg, no Xcode tools.
Later launches take a few seconds and need no network.

Requirements: **macOS 13.4 or later on Intel, macOS 14.0 or later on Apple
Silicon** (measured on each engine, see `min_macos` below), about 3 GB of free
disk space.

**Status, January 2027: only the Intel engine is published** (built and
tested on an Intel Mac, release `v2.3.0`). The Apple Silicon engine has been
built and tested on an M1 and is not published yet: until it is, the app says
on such a Mac that no engine is published for it. See
[Publishing a release](#publishing-a-release).

### First launch: Gatekeeper

The app is **ad-hoc signed, not signed with an Apple Developer ID** (that needs
a paid Apple Developer account). macOS therefore stops the first launch of a
copy downloaded with a web browser:

- **macOS 15 and later**: opening the app shows *"Apple could not verify
  'StemTube Desktop' is free of malware…"* → click **Done**, then open
  **System Settings → Privacy & Security**, scroll down to *"StemTube Desktop
  was blocked…"* and click **Open Anyway** (asked once).
- **macOS 13 / 14**: right-click the app → **Open** → **Open**.

Alternative that skips the prompt — install from the Terminal (a file fetched
by `curl` carries no quarantine flag):

```bash
curl -fsSL https://raw.githubusercontent.com/benasterisk/stemtube-desktop-app/macos-variant/macos-installer/install.sh | bash
```

The real fix is a Developer ID signature plus notarization; `build-app.sh`
already takes `CODESIGN_IDENTITY` and `NOTARY_PROFILE` for the day a
certificate exists (that path has not been exercised yet).

The engine itself is downloaded by the app, not by a browser, so it is never
quarantined. Because the engine listens on the local network (other devices
can open the mixer), the macOS firewall, when it is on, asks once whether
`python3.12` may accept incoming connections.

## Where things live

| Path | Content |
|------|---------|
| `/Applications/StemTube Desktop.app` | the shell (this folder's `app/`) |
| `~/Library/Application Support/StemTube Desktop/engine/` | the engine: `python/` (CPython 3.12 + every dependency), `app/` (the application code, patched by the updater), `run.sh`, `stemtube-engine.json` |
| `~/Library/Application Support/StemTube Desktop/data/` | library, stems, database, settings — never touched by an update or an engine replacement |
| `~/Library/Logs/StemTube Desktop/` | `shell.log` (the app), `engine.log` (the server; `engine.log.1` = previous session) |
| `~/.cache/torch`, `~/.cache/huggingface` | AI models, downloaded on first use |

Uninstall: delete the app and the two `StemTube Desktop` folders above.

## Updates — all automatic

1. **Application files** (Python, JavaScript, templates): the in-app updater
   (`core/updater.py`), exactly as on Windows/Linux but with its own manifest,
   **`update/manifest-macos.json`** on the `macos-variant` branch. Checked at
   start (at most once a day) and from *Settings → Check now*; changed files
   are downloaded, sha256-checked, applied atomically, and the engine restarts
   in place. The control window shows *Updating StemTube…* meanwhile.
2. **The engine** (Python, torch, any compiled dependency — what the updater
   cannot deliver): **`update/engine-macos.json`** states the current engine
   *generation* and where each architecture's archive is. The app reads it at
   every launch; when the published generation is higher than the installed
   one, it downloads the new engine and swaps it in. If that fails (offline),
   the installed engine keeps working.
3. **The app shell**: it rarely changes. When `app.version` in
   `engine-macos.json` is newer than the installed app, the control window
   shows a link to the new disk image.

## Files

| File | Purpose |
|------|---------|
| `app/main.swift` | The shell: control window, engine download / verification / replacement, engine lifetime. AppKit only, one file. |
| `app/Info.plist` | Bundle metadata (version filled in at build time). |
| `build-app.sh` | Compiles the universal shell with `swiftc`, builds the icon, the `.app` and the `.dmg`. |
| `build-engine.sh` | Builds the engine for the architecture of the Mac it runs on. |
| `engine/run.sh` | The engine's entry point (the `AppRun` of macOS), copied to the engine root. |
| `engine_tools.py` | Build helpers: prefer wheels built for older macOS, measure the macOS floor, stamp the engine. |
| `smoke-test.sh` | Tests an engine tree without the shell (`--full` adds a Demucs separation). |
| `install.sh` | Optional one-line Terminal install. |
| `../.github/workflows/build-macos.yml` | CI: both engines (Intel and Apple Silicon runners) + the app, attached to a release. |
| `../tools/serve_manifest.py` | Serves a manifest and its files locally, to try an update before pushing it. |

## Building

```bash
macos-installer/build-app.sh       # -> build/out/StemTube-Desktop-macOS.dmg   (~1 min)
macos-installer/build-engine.sh    # -> build/out/StemTube-engine-macos-<arch>.tar.gz (~15 min)
```

Both need only the Xcode Command Line Tools. `build-engine.sh`:

- takes the source from `git archive <ref>` (default `HEAD`) — **uncommitted
  changes are not included**: the updater relies on "engine == that commit";
- unpacks python-build-standalone (same pin as the Linux engine) and fills it
  with `setup_desktop.py --no-venv --bundle-ffmpeg`, so the dependency list
  and the Intel pins (torch 2.2.2, numpy 1.26, single OpenMP runtime) have one
  source of truth;
- swaps wheels built for the builder's macOS for the same version built for an
  older macOS when one exists (scipy), compiles what must be compiled with a
  macOS 11 deployment target, then **measures** the real floor on every binary
  and writes it to `stemtube-engine.json` (`min_macos`);
- runs `smoke-test.sh` (the real server, with pip cut off from the network so
  that it cannot change the engine), removes what that server left beside
  `app.py`, strips bytecode caches and dead console scripts, **refuses an app
  tree that is not the commit plus ffmpeg**, and packs the archive with its
  `.sha256`.

An engine can only be built on its own architecture. The Intel one can be
built on any Intel Mac; the Apple Silicon one needs an Apple Silicon Mac or the
CI workflow.

**The CI workflow has never run.** GitHub Actions is disabled for this
repository on GitHub's side: its Actions page says *"GitHub Actions is
currently disabled for this repository. Please reach out to GitHub Support
for assistance"*, while the repository setting (and the REST API) say it is
enabled. A pushed tag creates no run and no error — the tag `macos-v2.3.0`
(the commit engine generation 1 was built from) is there and triggered
nothing. Once GitHub lifts that, delete and re-push the tag (or push a new
one) to start the build, and expect to debug the Apple Silicon job: nothing
in it has been exercised yet.

## Publishing a release

```bash
# 1. Build: push a tag (v2.3.0 / macos-v2.3.0) or run the "Build macOS engine
#    and app" workflow — or build locally as above.
# 2. Put the three files on the release every platform shares:
gh release upload v2.3.0 \
  StemTube-Desktop-macOS.dmg StemTube-Desktop-macOS.dmg.sha256 \
  StemTube-engine-macos-x86_64.tar.gz StemTube-engine-macos-x86_64.tar.gz.sha256 \
  StemTube-engine-macos-arm64.tar.gz StemTube-engine-macos-arm64.tar.gz.sha256 \
  --repo benasterisk/stemtube-desktop-releases --clobber
# 3. Tell installed apps where the engines are: copy the "commit / url / sha256 /
#    size / min_macos" entry each engine build prints into update/engine-macos.json.
# 4. Regenerate the file manifest (see below), commit both, push macos-variant.
```

`update/engine-macos.json`:

```json
{
  "generation": 1,
  "app": { "version": "2.3.0", "url": "https://github.com/benasterisk/stemtube-desktop-releases/releases/latest" },
  "engines": {
    "x86_64": { "commit": "3e22cac", "url": "https://…/StemTube-engine-macos-x86_64.tar.gz", "sha256": "…", "size": 486892049, "min_macos": "13.4" },
    "arm64":  { "commit": "…", "url": "https://…/StemTube-engine-macos-arm64.tar.gz", "sha256": "…", "size": 0, "min_macos": "…" }
  }
}
```

An architecture missing from `engines` makes the app say that no engine is
published for that Mac yet — nothing is downloaded blindly. `commit` is not
read by the app: it tells `gen_manifest.py` which commit each published engine
starts from (see below).

## Publishing an update (no new engine)

Commit and push the change on `macos-variant`, then:

```bash
python tools/gen_manifest.py <engine_commit> HEAD \
    --out update/manifest-macos.json --keep-also-from \
    --engine-index update/engine-macos.json
git add update/manifest-macos.json && git commit -m "chore(update): macOS manifest" && git push
```

`<engine_commit>` is the `commit` of the **oldest engine still in use**
(`stemtube-engine.json`, also printed by `build-engine.sh`). The manifest lists
every file changed since that commit, so any install between it and `HEAD` ends
up identical to `HEAD`. The updater only accepts an install whose commit the
manifest names, so two options name them:

- `--keep-also-from` carries over the starting points of the manifest being
  replaced (its base, its earlier targets);
- `--engine-index` reads the `commit` of every published engine: one built
  after the base (the other architecture, built later) becomes a starting
  point; one built *before* the base stops the tool — its installs could never
  be updated, the base is wrong.

An engine built from a commit newer than the manifest's target simply reports
"up to date" (the manifest carries `target_time`, the engine `commit_time`).

**Bump `ENGINE_GENERATION`** (in `build-engine.sh`, and `generation` in
`engine-macos.json`) when the change cannot travel as files: torch, Python, any
compiled dependency, `run.sh`. New *pure-Python* dependencies do not need it:
add them to `update/deps.json` and the updater installs them with pip (on
Intel under the torch/numpy constraints, see `run.sh`).

## Testing

```bash
# an engine, without the shell
macos-installer/smoke-test.sh macos-installer/build/engine-$(uname -m)/engine --full

# an update, before pushing it (file URLs point at the local server)
python tools/gen_manifest.py <engine_commit> HEAD --out /tmp/manifest.json \
    --raw-base http://127.0.0.1:8766
python tools/serve_manifest.py /tmp/manifest.json
STEMTUBE_UPDATE_MANIFEST_URL=http://127.0.0.1:8766/manifest.json \
    "/Applications/StemTube Desktop.app/Contents/MacOS/StemTube Desktop"
```

Environment variables read by the shell, for tests only:

| Variable | Effect |
|----------|--------|
| `STEMTUBE_SUPPORT_DIR` | Use this folder instead of `~/Library/Application Support/StemTube Desktop` (engine, data and logs) — a throw-away install. |
| `STEMTUBE_ENGINE_INDEX_URL` | Read the engine index from this address (e.g. a local `python -m http.server`). |
| `STEMTUBE_NO_BROWSER=1` | Do not open the browser. |
| `STEMTUBE_SHELL_SNAPSHOT_DIR` | Write a PNG of the window at each state change (no screen-recording permission needed). |

They are passed on to the engine, so `STEMTUBE_UPDATE_MANIFEST_URL` and
`STEMTUBE_USE_MPS=1` work the same way.
