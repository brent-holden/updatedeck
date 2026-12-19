# UpdateDeck

UpdateDeck is a small, **read-only** update aggregator for Fedora. It collects
available RPM, Flatpak, and (optionally) AppImage updates into one GTK4/
libadwaita inbox, shows local AppStream release notes when a defensible match
exists, and hands the actual transaction off to GNOME Software.

It is inspired by the macOS app **Latest**, which presents a unified update
inbox with consistent release notes. UpdateDeck does not claim feature parity
with Latest: it is a thin cache reader, not a package manager, and its
release-note coverage is limited by what Fedora and Flatpak AppStream catalogs
actually ship.

## What it does

- **RPM (dnf5):** runs exactly `dnf5 --cacheonly check-update --json` and parses
  the `upgrades` array. JSON mode exits 0 even when updates exist, so exit 100
  is only accepted by the legacy plain-text parser. Installed versions are
  joined from `rpm -qa`; a failed join leaves the installed version null.
- **Flatpak:** enumerates system and user installations, then queries each
  remote independently with
  `flatpak [--system|--user] remote-ls --updates --cached --app ...`.
  A remote with no cached summary cannot hide updates from healthy remotes.
  Installed versions come from `flatpak list --app`; runtimes are excluded.
- **AppImage (optional):** detects the Gear Lever Flatpak
  (`it.mijorus.gearlever`) with `flatpak info`, requires version 3.0+, and runs
  `flatpak run it.mijorus.gearlever --list-updates --json`. Null candidate
  versions and network/malformed-output failures are tolerated and isolated.
- **AppStream:** indexes plain XML and gzip catalogs from
  `/usr/share/swcatalog/xml`, `/var/cache/swcatalog/xml`, and the default
  system/user Flatpak `appstream/<remote>/<arch>/active` locations. It ignores
  `cache/*.xb`, deduplicates symlink targets and `.xml`/`.xml.gz` copies,
  matches RPM `<pkgname>` and Flatpak app IDs (with `.desktop` normalization),
  prefers the update's own Flatpak remote, and accepts legacy `desktop`
  components and `timestamp` dates.
- **Release notes:** uses the candidate's exact release when present. Otherwise
  it either labels notes as belonging to another version or shows the honest
  "No release notes available" fallback. Descriptions are converted to
  plain text through an allowlist; they are never interpreted as Pango markup.
  Localized fields use the current locale with a C fallback.
- **GTK inbox:** source filter (All/RPM/Flatpak/AppImage), per-source error
  banner with a diagnostics dialog, version/details pane, cache age display,
  refresh button, and **Open in Software**.
- **CLI:** `check`, `notes`, and `sources`, with stable versioned JSON.
- **Optional timer/notifications:** `updatedeck install-timer` writes only
  user units under `$XDG_CONFIG_HOME/systemd/user`, uses `systemctl --user`,
  and deduplicates notifications under `$XDG_STATE_HOME/updatedeck`.

## What it deliberately does not do

- It never runs `dnf upgrade`, `dnf install`, `flatpak update`,
  `flatpak install`, `flatpak uninstall`, or any other package transaction.
- It never asks for root and never uses `sudo`.
- It never refreshes repository metadata. dnf5 is always `--cacheonly`;
  Flatpak is always `--cached`. **Refresh means re-reading existing caches.**
  If metadata has never been downloaded, results may be empty or report an
  error until GNOME Software or the package tools populate their caches.
- It does not enumerate release notes for every installed application. Notes
  are shown for update rows with a defensible AppStream match, and `notes`
  can query an arbitrary package/app ID on demand.
- It does not manage AppImages itself; Gear Lever is an optional discovery
  source, and its `--list-updates` may perform its own network checks.

"Read-only" refers to package/system state. UpdateDeck writes its own
normalized cache, AppStream index, notification dedupe state, and (only when
explicitly requested) user systemd units. dnf5/Flatpak may also maintain
their own user caches.

## Dependencies

Required on Fedora 45+:

- Python 3.11+
- PyGObject, GTK4, libadwaita (`python3-gobject`, `gtk4`, `libadwaita`)

Optional runtime tools, detected independently:

- `dnf5` and `rpm` for RPM updates
- `flatpak` for Flatpak updates and Gear Lever detection
- `gnome-software` for the Open in Software handoff
- `notify-send` for timer notifications
- `systemctl` for the optional user timer

## Install

### Flatpak

```bash
flatpak install --user https://brent-holden.github.io/updatedeck/updatedeck.flatpakref
```

The Flatpak runs host package tools through `flatpak-spawn --host` and reads
host caches/AppStream catalogs. Its sandbox permissions are intentionally
broad (`--filesystem=host`) because it is a cache reader for the host system;
it never performs a package transaction.

### Fedora RPM / Ubuntu DEB

Build the packages (see [Packages](#packages)) and install them:

```bash
sudo dnf install dist/updatedeck-0.1.0-1.*.noarch.rpm     # Fedora
sudo apt install ./dist/updatedeck_0.1.0_all.deb           # Ubuntu
```

The packages install `/usr/share/updatedeck`, the `/usr/bin/updatedeck`
launcher, desktop entry, metainfo, icon, license, and user systemd units.

### User-local installer

Inspect the installer first; it does not require root:

```bash
./install.sh
```

This installs the package under `$XDG_DATA_HOME/updatedeck`, a launcher at
`~/.local/bin/updatedeck`, the desktop entry, AppStream metainfo, SVG icon, and
unit templates. Ensure `~/.local/bin` is on `PATH`. To remove the application
files:

```bash
./install.sh --uninstall
```

The timer is **not** enabled by `install.sh`. Enable it explicitly:

```bash
updatedeck install-timer --interval daily   # hourly|daily|weekly
updatedeck install-timer --uninstall
```

For development, run from the checkout with `PYTHONPATH=.` or install the
`pyproject.toml` console entry point in a venv.

## Packages

All package builds write to `dist/` (ignored by git):

| Command | Output | Notes |
| --- | --- | --- |
| `packaging/build-rpm.sh` | `dist/updatedeck-<version>-1.*.noarch.rpm` | Needs `rpm-build`, `desktop-file-utils`. |
| `packaging/build-deb.sh` | `dist/updatedeck_<version>_all.deb` | Uses `dpkg-deb`, or a rootless Ubuntu 26.04 container when `dpkg-deb` is absent. |
| `packaging/build-flatpak.sh` | `dist/flatpak-repo/` and `dist/updatedeck-<version>.flatpak` | Unsigned local OSTree repo plus single-file bundle. Needs `flatpak-builder` and the GNOME 51 SDK/Platform. |

`packaging/stage.sh` is the shared RPM/DEB staging layout. Fedora dependencies
are `python3`, `python3-gobject`, `gtk4`, and `libadwaita`, with `dnf5`, `rpm`,
`flatpak`, `gnome-software`, `libnotify`, and `systemd` recommended. The DEB
uses `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, and the corresponding
Ubuntu tools; `dnf5`/`dnf` and `rpm` are optional suggestions.

The Flatpak manifest is `flatpak/io.github.updatedeck.UpdateDeck.yml`. It uses
the GNOME 51 runtime, `--share=ipc`, Wayland/fallback-X11, DRI, host
filesystem access, and `--talk-name=org.freedesktop.Flatpak`. Host AppStream
and Flatpak system paths are mapped under `/run/host`.

## Host command execution

The shared command runner (`updatedeck/util.py`) supports the Flatpak sandbox.
When `UPDATEDECK_HOST_EXEC=1`, these host-only commands are prefixed with
`flatpak-spawn --host`:

```text
dnf5, rpm, flatpak, systemctl, notify-send, gnome-software
```

Normal installs leave the variable unset, so behavior is unchanged. Commands
are always argument arrays with `shell=False`; an already-wrapped command is
never prefixed twice. Source availability checks, notifications, the optional
timer, and the GNOME Software handoff all use the same host-exec path.

## Run

```bash
updatedeck                 # GTK inbox
updatedeck check           # human-readable cached check
updatedeck check --json    # stable JSON result
updatedeck check --source flatpak --json
updatedeck notes firefox --json
updatedeck notes org.gnome.TextEditor
updatedeck sources --json
```

### CLI contract

`check --json` emits `schema_version`, `generated_at`, per-source
`checked_at`/`status`/`error`/`updates`, a flattened `updates` array, and a
`summary`. Source status is `ok`, `partial`, `error`, or `unavailable`.
Exit status is 0 when a check completed, including updates and partial source
failures; nonzero is reserved for usage errors or total failure (no requested
source could be checked). `notes` exits 0 with a `not_found` status when no
metadata matches, and uses `status: no_notes` rather than failing when a
component has no release description.

### GNOME Software handoff

- Flatpak: `gnome-software --details=<AppStream app ID>`
- RPM: `gnome-software --details-pkg=<package name>`

The button is disabled when GNOME Software or a handoff target is unavailable.
UpdateDeck never assumes `appstream://<pkgname>` resolves RPM packages.

## UI

The window is a two-pane libadwaita inbox. The sidebar has the source filter
and update list; the content pane shows installed/candidate versions, package
or app ID, architecture, branch, repository/remote, metadata cache age, and
release notes. A banner surfaces real source failures (optional missing tools
are kept in the diagnostics dialog instead of nagging), and the refresh button
re-reads caches only. All metadata-derived text is rendered with markup
disabled.

## Cache and state locations

- Normalized check cache: `$XDG_CACHE_HOME/updatedeck/check.json`
- AppStream index cache: `$XDG_CACHE_HOME/updatedeck/appstream-index.json`
- Notification dedupe state: `$XDG_STATE_HOME/updatedeck/notified.json`
- User units: `$XDG_CONFIG_HOME/systemd/user/updatedeck.{service,timer}`

Cache/state files are written atomically with mode 0600; directories are 0700.
A corrupt or unknown-schema cache is ignored rather than crashing the CLI/UI.

## Coverage and limitations

| Area | Coverage | Known limitations |
| --- | --- | --- |
| RPM updates | dnf5 cache-only JSON, installed join via `rpm -qa` | No metadata refresh; if dnf5 is absent the source is unavailable. Installed version is null when the RPM join fails. |
| RPM release notes | Exact `<pkgname>` match in local AppStream catalogs | Most Fedora RPMs have no release description. Candidate EVR and AppStream release versions can differ; mismatches are labeled, never presented as exact. |
| Flatpak updates | Default system/user installations, per-remote `--cached`, `--app` only | Custom Flatpak installations are out of scope. One remote can be stale/broken while others succeed; status is `partial`. |
| Flatpak notes | Exact app ID with `.desktop` normalization, remote-preferred | Duplicate IDs across remotes are kept distinct; only the best match is shown for a row. |
| AppImage | Optional Gear Lever 3.0+ discovery | Gear Lever may be absent/old/offline; candidate versions may be null; no AppImage notes or GNOME Software handoff. |
| AppStream | XML and XML.gz, system swcatalog + default Flatpak active catalogs | `.xb` caches are intentionally ignored. Custom catalog locations are not auto-discovered. |
| Installed-app notes | `notes PACKAGE_OR_APP_ID` on demand | No full installed-app enumeration in v1. |
| Timer | User-only, idempotent `install-timer`, notification dedupe | Requires `systemctl --user` and `notify-send`; not enabled by `install.sh`. |
| Flatpak sandbox | Host tools via `flatpak-spawn --host`, host caches under `/run/host` | Needs the corresponding host tools; `--filesystem=host` grants broad read access. The optional timer requires host `systemctl --user`. |

## Safety and test design

All subprocesses use argument arrays with `shell=False`, a 30-second default
timeout, and a 4 MiB per-stream output cap. AppStream XML is streamed with a
128 MiB decompressed cap (64 MiB compressed), DTD/entity declarations are
rejected, and per-file gzip/XML failures are isolated. Cache/state writes are
atomic and user-only.

The test suite is fixture-driven and hermetic:

- Fake `dnf5`, `rpm`, `flatpak`, `flatpak-spawn`, `gnome-software`,
  `systemctl`, and `notify-send` executables are placed first on `PATH` and log
  their exact argv. Tests assert the cache-only/no-transaction argv and reject
  `upgrade`, `install`, `remove`, `refresh`, and similar tokens.
- `tests/headless.sh` starts a private Xvfb (Unix sockets only) and a private
  `dbus-run-session`, with temporary `HOME`/`XDG_*` directories,
  `GSETTINGS_BACKEND=memory`, `GTK_A11Y=none`, and no host display/session bus.
  The host's `DISPLAY` and `DBUS_SESSION_BUS_ADDRESS` are recorded only so the
  isolation test can prove the test values differ.
- An autouse fixture installs `tests/support/updatedeck_test_guard.py`: it
  blocks AF_INET/AF_INET6 sockets, `shell=True`, and real package/desktop
  commands even by absolute path. A `sitecustomize` installs the same guard in
  Python child processes. A safe `PATH` contains ordinary utilities but omits
  `dnf5`, `rpm`, `flatpak`, `systemctl`, `gnome-software`, `xdg-open`,
  `pkexec`, `apt`, `dpkg`, and similar tools.
- `tests/test_isolation.py` proves IPv4/IPv6 are blocked, the host display/bus
  are absent or replaced, real host tools are not on the safe path, and child
  Python processes inherit the guard.
- Every test uses temporary `HOME`/`XDG_*` directories. Host AppStream and
  Flatpak locations are redirected to empty temporary directories.
- Realistic AppStream fixtures cover plain/gzip catalogs, legacy `desktop`
  components, timestamps, localized fields, duplicate IDs, malformed XML,
  DTD input, remote preference, exact/mismatched releases, and missing notes.
- The GTK smoke test runs inside the same private Xvfb/D-Bus session with
  `GSETTINGS_BACKEND=memory`, `GDK_BACKEND=x11`, and temporary state.

## Exact verification results

Run on 2026-12-18 in this checkout (Fedora 45, Python 3.15.3, GTK 4.24,
libadwaita 1.10):

```text
$ tests/headless.sh
headless: DISPLAY=:90 (host: :0)
headless: private D-Bus via dbus-run-session
headless: HOME=/tmp/updatedeck-headless.KRGAMM/home
headless: PATH=/home/bholden/Code/updatedeck/tests/fakebin:/tmp/updatedeck-headless.KRGAMM/safe-bin
headless: DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/dbus-4fKFpkyOO8,guid=a59461217d6a37346b712b1b6b25ff5e
112 passed in 5.35s
GTK_SMOKE_OK app_id=io.github.updatedeck.UpdateDeck updates=6 banner=True
```

The Xvfb run emits environmental MESA/DRI3 and xdg-desktop-portal warnings
(no portal/secret service exists in the throwaway session); the application
assertions complete without a traceback. No real package manager transaction
or metadata refresh is invoked by the tests.

Package builds and clean-container install tests:

```text
$ packaging/build-rpm.sh
/home/bholden/Code/updatedeck/dist/updatedeck-0.1.0-1.fc45.noarch.rpm

$ podman run --rm -v "$PWD/dist:/dist:ro,Z" registry.fedoraproject.org/fedora:45 ...
RPM_INSTALL_OK
updatedeck-0.1.0-1.fc45.noarch
UpdateDeck 0.1.0
IMPORT_OK 0.1.0 io.github.updatedeck.UpdateDeck
RPM_LAYOUT_OK

$ packaging/build-deb.sh
/home/bholden/Code/updatedeck/dist/updatedeck_0.1.0_all.deb

$ podman run --rm -v "$PWD/dist:/dist:ro,Z" docker.io/library/ubuntu:26.04 ...
DEB_INSTALL_OK
updatedeck	0.1.0
UpdateDeck 0.1.0
IMPORT_OK 0.1.0 io.github.updatedeck.UpdateDeck
DEB_LAYOUT_OK

$ packaging/build-flatpak.sh
...
-rw-r--r-- 1 bholden bholden 111488 Dec 18 22:50 dist/updatedeck-0.1.0.flatpak
Unsigned local repository: dist/flatpak-repo

$ flatpak install --user -y dist/updatedeck-0.1.0.flatpak
...
Installation complete.
$ flatpak run io.github.updatedeck.UpdateDeck --version
UpdateDeck 0.1.0
$ flatpak uninstall --user -y io.github.updatedeck.UpdateDeck
...
Uninstall complete.
UNINSTALLED_OK
```

## Project layout

```text
updatedeck/
  cli.py, model.py, cache.py, appstream.py, util.py
  handoff.py, notifications.py, timer.py
  sources/{dnf,flatpak,appimage}.py
  ui/{application,window}.py
data/                 desktop entry, metainfo, SVG icon, systemd units
packaging/            stage.sh, updatedeck.spec, RPM/DEB/Flatpak build scripts
flatpak/              Flatpak manifest and /app launcher
site/                 GitHub Pages landing page
tests/
  headless.sh         private Xvfb + D-Bus hermetic test runner
  support/            socket/host-tool guard, safe PATH builder, sitecustomize
  fakebin/            logging fakes, including flatpak-spawn
  fixtures/           dnf/Flatpak/AppStream/Gear Lever fixtures
  test_isolation.py   network/host/desktop escape tests
  test_hostexec.py    exact flatpak-spawn --host argv tests
  gtk_smoke.py        GTK smoke test run inside the headless session
scripts/verify-all.sh pytest + CLI + validators + systemd verify + Xvfb smoke
install.sh            user-local installer (no root)
.github/workflows/    CI (headless tests + RPM/DEB) and release builds
```

## License

MIT.