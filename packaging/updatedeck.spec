%global app_id io.github.updatedeck.UpdateDeck
%global userunitdir %{_prefix}/lib/systemd/user
%{!?updatedeck_version:%global updatedeck_version 0.1.0}
%{!?updatedeck_date:%global updatedeck_date Thu Dec 18 2026}

Name:           updatedeck
Version:        %{updatedeck_version}
Release:        1%{?dist}
Summary:        Read-only update inbox for RPM, Flatpak, and AppImage updates
License:        MIT
URL:            https://github.com/brent-holden/updatedeck
BuildArch:      noarch

BuildRequires:  desktop-file-utils

Requires:       python3 >= 3.11
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita

# Optional runtime tools, detected independently by UpdateDeck.
Recommends:     dnf5
Recommends:     rpm
Recommends:     flatpak
Recommends:     gnome-software
Recommends:     libnotify
Recommends:     systemd

%description
UpdateDeck gathers available RPM, Flatpak, and optional AppImage updates
into one read-only GTK4/libadwaita inbox. It reads local package caches only:
it never refreshes repository metadata and never installs, removes, or
upgrades anything. Release notes come from local AppStream catalogs when a
defensible match exists, and the actual transaction is handed off to GNOME
Software.

%prep
%build

%install
%{updatedeck_src}/packaging/stage.sh %{buildroot}

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/%{app_id}.desktop

%files
%license %{_datadir}/licenses/updatedeck/LICENSE
%doc %{_datadir}/doc/updatedeck/README.md
%{_bindir}/updatedeck
%{_datadir}/updatedeck/
%{_datadir}/applications/%{app_id}.desktop
%{_datadir}/metainfo/%{app_id}.metainfo.xml
%{_datadir}/icons/hicolor/scalable/apps/%{app_id}.svg
%{userunitdir}/updatedeck.service
%{userunitdir}/updatedeck.timer

%changelog
* %{updatedeck_date} Brent Holden <brent.holden@gmail.com> - %{updatedeck_version}-1
- UpdateDeck %{updatedeck_version}; see https://github.com/brent-holden/updatedeck/releases