# UpdateDeck implementation plan

## Problem and evidence

Latest provides a unified update inbox and consistent release notes on macOS. Fedora's GNOME
Software already handles RPM/dnf5 and Flatpak updates, while Gear Lever can discover AppImage
updates, but they remain separate tools with inconsistent release-note coverage. UpdateDeck will
be a thin, read-only aggregation layer, not a package manager.

## Scope

- Sources: `dnf5 check-update` for Fedora RPMs, `flatpak remote-ls --updates` for Flatpaks, and
  optional Gear Lever CLI discovery for AppImages.
- Normalize name, source, installed/candidate version, summary, application ID, and release notes.
- Read local AppStream XML/XML.gz catalogs and match RPM `<pkgname>` and Flatpak application IDs.
  Show release notes for both updates and installed apps when metadata exists.
- GTK4/libadwaita update inbox with source filters, refresh, details/release notes, and an
  **Open in Software** action. UpdateDeck never invokes `dnf upgrade` or `flatpak update` itself.
- CLI: `updatedeck check [--json] [--source dnf|flatpak|appimage]`,
  `updatedeck notes APP_OR_PACKAGE [--json]`, and `updatedeck sources`.
- Optional user-level systemd service/timer for cached checks and notifications, installed only
  by an explicit `updatedeck install-timer` command.

## Behavior and failure handling

- Treat dnf exit status 100 as “updates available,” 0 as “none,” and other statuses as errors.
  Preserve stderr for diagnostics without presenting it as an update.
- Detect missing optional tools (dnf5, flatpak, Gear Lever) independently. One failed source must
  not hide successful results from another.
- Cache normalized results under `$XDG_CACHE_HOME/updatedeck`; include timestamps and source
  errors. Never require root and never refresh repository metadata implicitly.
- Bound subprocess runtime and output size. Use argument arrays and no shell interpolation.
- AppStream parsing must tolerate malformed/unrelated components, missing fields, compressed
  catalogs, and duplicate IDs.

## Architecture

- `sources/dnf.py`, `sources/flatpak.py`, `sources/appimage.py`: source adapters with fixtures.
- `appstream.py`: streaming XML/gzip catalog index and package/ID matching.
- `model.py`: update/application records, JSON cache, merge and dedupe rules.
- `window.py` / `application.py`: GTK4/libadwaita UI, CLI, notifications, and optional timer.
- `data/`: desktop entry, AppStream metainfo, SVG icon, systemd user units.

## Verification

- Fixture-driven parser tests for dnf output and exit codes 0/100/other, Flatpak JSON/columns,
  Gear Lever output, and source failures.
- AppStream tests for XML and XML.gz, RPM package matching, Flatpak ID matching, release notes,
  duplicates, and malformed metadata.
- CLI integration test with fake executables placed first in `PATH`, proving no real package
  operation occurs and partial results survive a source failure.
- GTK smoke test under Xvfb, desktop/AppStream validation, and `./scripts/verify-all.sh`.

## Binding review addendum

The independent review in `PLAN_REVIEW.md` returned **REVISE**. The following decisions are now
binding and override conflicting earlier wording:

1. **Cache-only sources:** invoke `dnf5 --cacheonly check-update --json`; parse the `upgrades`
   array because JSON mode exits 0 even when updates exist. Exit 100 is accepted only for
   non-JSON mode. Never refresh repository metadata implicitly. Flatpak uses `--cached` and
   isolates system/user installations and individual remotes so one failure does not hide other
   results. Show cache age/staleness; Refresh re-reads caches only.
2. **Versions and identity:** join installed RPM versions from `rpm -qa`/`dnf5 repoquery
   --installed` and Flatpak versions from `flatpak list --app`; use null when a join fails.
   Identity is source + installation/remote + package/app ID + arch + branch as applicable.
   Preserve system/user and RPM/Flatpak duplicates; sorting is deterministic.
3. **AppStream:** index `/usr/share/swcatalog/xml`, `/var/cache/swcatalog/xml`, and default
   system/user Flatpak `appstream/<remote>/<arch>/active` catalogs, accepting plain XML and gzip
   but not `cache/*.xb`. Deduplicate symlink targets and `.xml`/`.xml.gz` copies. Match RPM by
   exact `<pkgname>` and Flatpak by exact app ID, preferring the update's remote. Accept legacy
   `desktop` components and `timestamp`/`date`. Use the candidate's exact release when present;
   otherwise label any newer notes as belonging to another version, or show the honest
   “No release notes available” fallback. Most RPMs may have no notes.
4. **Safe parsing and notes:** bound subprocess output/runtime, compressed/decompressed XML size,
   and reject DTD/external entities. Convert AppStream description fragments to an allowlisted
   plain-text representation, never trusted Pango markup. Handle localization with C fallback,
   malformed components, duplicate IDs, and per-file gzip/XML failures.
5. **CLI/read-only contract:** JSON has `schema_version`, per-source `checked_at`, `status`,
   `error`, and `updates`; exit 0 means the check completed (including updates/partial source
   failures), nonzero is for usage or total failure. Read-only means no package transactions or
   privilege escalation, not zero cache writes. `install-timer` is idempotent, user-only, uses
   `systemctl --user`, and notification dedupe state lives under XDG state/cache.
6. **Handoff and optional sources:** Open in Software uses `gnome-software --details=<AppStream
   ID>` for Flatpak and `--details-pkg=<package>` for RPM. Gear Lever is optional, detected via
   `flatpak info`/version, invoked as `flatpak run it.mijorus.gearlever --list-updates --json`,
   and tolerates null versions/network/malformed output. AppImage support must not delay the
   dependable dnf/Flatpak core. Release notes for all installed apps are out of scope for v1.
7. **Verification:** add the review's dnf JSON exit-0, per-remote failure, duplicate identity,
   null version, stale/corrupt cache, and candidate/AppStream mismatch tests. Use realistic
   AppStream fixtures, fake executables with exact-argv assertions, `appstreamcli validate
   --no-net`, `systemd-analyze --user verify`, and a hermetic Xvfb/D-Bus test with isolated
   HOME/XDG state and `GSETTINGS_BACKEND=memory`.
