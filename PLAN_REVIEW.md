# UpdateDeck plan review

**Verdict: REVISE.** The thin, read-only architecture is sound, but several CLI and
AppStream assumptions do not match Fedora 45 / GNOME 51. Fix the P0 items before
implementing; the scope cuts in P2 keep v1 achievable.

Verified on Fedora 45 with dnf5 5.4.10, Flatpak 1.18.6, GNOME Software 51.1,
AppStream 1.1.3, GTK4 4.24, libadwaita 1.10.

## P0 — correctness blockers

- [ ] **Do not use dnf5 exit 100 as the update signal in `--json` mode.**
  Observed: `dnf5 check-update --cacheonly --json` exited **0 while listing three
  upgrades**; plain `dnf5 check-update --cacheonly` exited 100 for the same state.
  Parse the `upgrades` array to decide whether updates exist. Treat 100 as valid
  only for non-JSON mode, and test exit 0/100/other in both modes. Also set
  `LC_ALL=C` for any non-JSON parsing.

- [ ] **Define where installed RPM/Flatpak versions come from.**
  dnf5 `--json` output contains only `name`, `arch`, `evr` (candidate), and
  `repository`; it has no installed EVR. `flatpak remote-ls --updates --json`
  contains candidate `version`, not the installed version. Either join against
  `dnf5 repoquery --installed` / `rpm -qa` and `flatpak list --app`, or remove
  installed-version claims from the model and UI.

- [ ] **Make “never refresh repository metadata implicitly” concrete.**
  Plain `dnf5 check-update` performed network metadata refreshes as the user
  (including visible 401/repo errors); use `dnf5 --cacheonly check-update`.
  `flatpak remote-ls --updates --cached` avoids stale-cache network access, but
  one remote without a cached summary made the **entire** command fail here
  (`debug-origin`). Isolate Flatpak calls per installation and, at least on
  failure, per remote; preserve successful remotes and record the failed one.
  Show cache age/staleness and define the Refresh button as re-reading caches,
  not silently refreshing repositories.

- [ ] **Specify real AppStream catalog discovery and avoid duplicate ingestion.**
  Include `/usr/share/swcatalog/xml/*.xml[.gz]`,
  `/var/cache/swcatalog/xml/*.xml[.gz]`, and default system/user Flatpak catalogs
  under `/var/lib/flatpak/appstream/<remote>/<arch>/active/` and
  `$XDG_DATA_HOME/flatpak/appstream/<remote>/<arch>/active/` (both `.xml` and
  `.xml.gz` exist). Ignore `/var/cache/swcatalog/cache/*.xb`. Flatpak’s `active`
  path is a symlink into a hashed directory; do not glob both the symlink target
  and hashed directory, or parse both `appstream.xml` and `appstream.xml.gz`.
  Custom Flatpak installations can be declared out of scope for v1.

- [ ] **Reset release-note expectations for RPMs and define release selection.**
  In this host’s Fedora catalog only **308 of 2,517 components** have any release
  `<description>` (344 have a description or release URL). Most RPM updates will
  legitimately have no notes. Fedora also uses legacy `type="desktop"`, release
  `timestamp` (not only `date`), and often no description; accept
  `desktop`/`desktop-application`, `timestamp`/`date`, and show an honest
  “No release notes available” fallback plus optional release URL. Define whether
  notes must exactly match the candidate version or may fall back to the newest
  release; never present notes for a different version without labeling them.

- [ ] **Treat Gear Lever as an optional Flatpak CLI with a version gate and null
  versions.** Gear Lever has a CLI only since 3.0. Invoke
  `flatpak run it.mijorus.gearlever --list-updates --json`, not a presumed
  `gearlever` executable; detect it with `flatpak info`/`flatpak list` and check
  its version. Its current JSON has `schema_version: 1`, but
  `available_version` is always `null` in the implementation reviewed, and
  `--list-updates` performs network checks and exits 1 without Internet. Accept
  unknown candidate versions, bound runtime, tolerate extra stdout/logging,
  validate `schema_version`, and let AppImage failure not affect other sources.

## P1 — required design clarifications

- [ ] **Define update identity and dedupe.** Use source + installation/remote +
  package/app ID + arch + branch where applicable. The same Flatpak ID can exist
  in system and user installations or on multiple remotes; `origin` alone does
  not identify the installation. Do not collapse RPM and Flatpak builds merely
  because names or AppStream IDs match. Specify deterministic sorting and
  same-source duplicate handling.

- [ ] **Match AppStream per source/catalog.** RPM: exact `<pkgname>` match; many
  packages (including the currently available `claude-code` and
  `rpmfusion-*-release` updates) have no component, so this must be non-fatal.
  Flatpak: exact application ID, with `.desktop` normalization only where needed,
  preferring the catalog belonging to the update’s remote. Keep duplicate IDs
  from different remotes distinct. Handle components with no `<releases>` and
  malformed/unrelated components without failing the whole index.

- [ ] **Define safe notes rendering and localization.** AppStream descriptions
  are XML fragments (`<p>`, `<ul>`, `<li>`, links), not trusted Pango markup.
  Convert through an allowlist or plain text and escape ampersands/markup. Select
  localized component fields/`xml:lang` with a C fallback. Index catalogs once
  and invalidate by path/mtime/size rather than reparsing tens of MB per check.

- [ ] **Publish a stable CLI result contract.** Include `schema_version`,
  per-source `checked_at`, `status`, `error`, and `updates`; define CLI exit codes
  independently of dnf5 (for example 0 for a completed check even with updates,
  nonzero only for usage/total failure or a documented partial-failure policy).
  Decide whether `notes` returns success with empty notes or a distinct status.

- [ ] **Clarify read-only and timer/notification behavior.** Read-only should mean
  no package transactions and no privilege escalation; dnf5/Flatpak may still
  write user caches. State this. `install-timer` is the sole explicit writer:
  make it idempotent, write only under `$XDG_CONFIG_HOME/systemd/user` (with
  `~/.config` fallback), and use `systemctl --user`, never sudo. Add notification
  dedupe state (source + app + candidate version) under `$XDG_STATE_HOME` or the
  cache, timer interval/staleness policy, and a testable notification path that
  works from a non-UI process.

- [ ] **Specify “Open in Software” exactly.** GNOME Software 51 supports
  `gnome-software --details=<AppStream ID>` and
  `gnome-software --details-pkg=<package name>`. Use the former for Flatpak IDs
  and the latter for RPM package names, with a disabled/error state when GNOME
  Software or the target is unavailable. Do not assume `appstream://<pkgname>`
  resolves RPM packages.

- [ ] **Bound all untrusted input, not only subprocesses.** Use argument arrays,
  timeouts, output caps, and no shell. Also cap compressed/decompressed
  AppStream sizes, use streaming parse with element cleanup, reject DTD/external
  entities or use a hardened XML parser, and handle gzip/XML errors per file.
  Write cache/state atomically with user-only permissions and a schema version;
  a corrupt cache must not crash the UI or CLI.

## P2 — testability and scope control

- [ ] **Add the failure cases the current test list misses:** dnf5 JSON with
  updates but exit 0; dnf5 JSON error output; one Flatpak remote failing while
  others succeed; system-vs-user duplicate IDs; runtime exclusion (`--app`) or an
  explicit runtime policy; Gear Lever absent/old/no-network/malformed JSON/null
  versions; stale and corrupt caches; candidate/AppStream version mismatch.
  Fake `dnf5`, `flatpak`, `gnome-software`, `systemctl`, and `notify-send` on
  `PATH`, and assert exact argv so no transaction or metadata-refresh command
  can slip in.

- [ ] **Use realistic AppStream fixtures:** gzipped and plain XML, Fedora legacy
  `desktop` components, `timestamp`, missing descriptions, duplicate IDs,
  localized fields, Flatpak `active`-style layouts, and both `.xml`/`.xml.gz`
  copies. Validate shipped metadata with `desktop-file-validate` and
  `appstreamcli validate --no-net`; verify user units with
  `systemd-analyze --user verify`.

- [ ] **Make the GTK smoke test hermetic.** Xvfb is available, but force
  `GDK_BACKEND=x11`, use `dbus-run-session`, temporary `HOME`/`XDG_*` directories,
  and `GSETTINGS_BACKEND=memory` so the test does not touch the developer’s
  Wayland session, settings, caches, or real remotes. Test that source errors and
  empty states render without traceback.

- [ ] **Reduce v1 to the dependable core.** Recommended order:
  1. dnf5 (`--cacheonly --json`) + Flatpak updates, cache, CLI JSON, and honest
     per-source errors;
  2. AppStream notes with explicit coverage/fallback and safe rendering;
  3. GTK inbox and GNOME Software handoff;
  4. optional timer/notifications;
  5. optional Gear Lever/AppImage support.
  Defer “release notes for all installed apps” unless you also budget installed
  package/app enumeration; it is larger than update-only notes. It is acceptable
  for v1 to show notes only for rows that have a defensible AppStream match.

**Approval condition:** revise the plan with the P0 mechanics and the P1 identity,
failure, and notes-selection rules, and add the corresponding tests. The
read-only premise itself is viable and worth keeping.