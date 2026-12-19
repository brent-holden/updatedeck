from __future__ import annotations

import gzip
import os
from pathlib import Path

from updatedeck import appstream
from updatedeck.appstream import (
    CatalogFile,
    build_index,
    dedupe_catalogs,
    description_to_text,
    discover_catalogs,
    load_or_build_index,
    notes_for_component,
)


def test_plain_and_gzip_catalogs_and_rpm_match(appstream_fixtures):
    index = build_index(
        [
            CatalogFile(appstream_fixtures / "fedora.xml"),
            CatalogFile(appstream_fixtures / "gz" / "extra.xml.gz"),
        ],
        locale="C",
    )
    assert not index.errors
    firefox = index.find_rpm("firefox")
    assert len(firefox) == 1
    assert firefox[0].component_id == "org.mozilla.firefox.desktop"
    assert firefox[0].type == "desktop"  # legacy Fedora type is accepted
    gzip_app = index.find_rpm("gzip-app")
    assert len(gzip_app) == 1
    assert gzip_app[0].name == "Gzip App"


def test_dedupe_xml_gz_and_symlink_copies(appstream_fixtures, tmp_path):
    plain = tmp_path / "same.xml"
    plain.write_text("<components><component><id>org.same.App</id><name>Same</name></component></components>")
    gz = tmp_path / "same.xml.gz"
    gz.write_bytes(gzip.compress(plain.read_bytes()))
    link = tmp_path / "link.xml"
    link.symlink_to(plain)
    catalogs = dedupe_catalogs(
        [CatalogFile(plain), CatalogFile(gz), CatalogFile(link)]
    )
    assert len(catalogs) == 1
    assert catalogs[0].path == plain


def test_flatpak_active_layout_dedupes_parallel_copies(fake_env, appstream_fixtures, monkeypatch, tmp_path):
    system = tmp_path / "flatpak-system"
    active = system / "appstream" / "flathub" / "x86_64" / "active"
    active.mkdir(parents=True)
    source = appstream_fixtures / "flatpak" / "flathub" / "x86_64" / "active" / "appstream.xml"
    (active / "appstream.xml").write_text(source.read_text())
    (active / "appstream.xml.gz").write_bytes(gzip.compress(source.read_bytes()))
    monkeypatch.setenv("UPDATEDECK_FLATPAK_SYSTEM_DIR", str(system))
    monkeypatch.setenv("UPDATEDECK_FLATPAK_USER_DIR", str(tmp_path / "no-user"))
    catalogs = discover_catalogs()
    assert len(catalogs) == 1
    assert catalogs[0].origin == "flathub"
    assert catalogs[0].installation == "system"


def test_malformed_and_dtd_files_are_isolated(appstream_fixtures):
    index = build_index(
        [
            CatalogFile(appstream_fixtures / "malformed.xml"),
            CatalogFile(appstream_fixtures / "dtd.xml"),
            CatalogFile(appstream_fixtures / "fedora.xml"),
        ],
        locale="C",
    )
    assert len(index.find_rpm("firefox")) == 1
    error_paths = {Path(error["path"]).name for error in index.errors}
    assert error_paths == {"malformed.xml", "dtd.xml"}
    assert any("UnsafeXML" in error["error"] for error in index.errors)


def test_decompressed_size_limit(appstream_fixtures, monkeypatch):
    monkeypatch.setattr(appstream, "MAX_DECOMPRESSED_BYTES", 512)
    index = build_index([CatalogFile(appstream_fixtures / "fedora.xml")], locale="C")
    assert index.components == []
    assert "exceeds" in index.errors[0]["error"]


def test_localized_fields_with_c_fallback(appstream_fixtures):
    index_c = build_index([CatalogFile(appstream_fixtures / "fedora.xml")], locale="C")
    component = index_c.find_rpm("localized")[0]
    assert component.name == "Localized C"
    assert component.summary == "C summary"
    assert component.releases[0].description == "C release."

    index_de = build_index([CatalogFile(appstream_fixtures / "fedora.xml")], locale="de_DE")
    localized = index_de.find_rpm("localized")[0]
    assert localized.name == "Lokalisiert"
    assert localized.releases[0].description == "C release."


def test_description_is_safe_plain_text(appstream_fixtures):
    index = build_index([CatalogFile(appstream_fixtures / "fedora.xml")], locale="C")
    firefox = index.find_rpm("firefox")[0]
    assert "Feature & security updates" in firefox.releases[0].description
    assert firefox.releases[1].description == "Old notes."
    candidate_notes = firefox.releases[0].description
    assert "a link (https://example.com/rel)" in candidate_notes
    assert "<a " not in candidate_notes

    editor = index.find_flatpak("org.gnome.TextEditor")
    assert editor is not None
    text = editor.releases[0].description
    assert "Use <b>bold</b> & enjoy editing." in text
    assert "raw text" in text
    assert editor.releases[0].description.count("<p>") == 0


def test_flatpak_id_normalization_and_remote_preference(appstream_fixtures):
    index = build_index(
        [
            CatalogFile(
                appstream_fixtures / "flatpak" / "flathub" / "x86_64" / "active" / "appstream.xml",
                origin="flathub",
                installation="system",
            ),
            CatalogFile(
                appstream_fixtures / "flatpak" / "fedora" / "x86_64" / "active" / "appstream.xml",
                origin="fedora",
                installation="system",
            ),
        ],
        locale="C",
    )
    assert index.find_flatpak("org.gnome.TextEditor", remote="flathub").name == (
        "GNOME Text Editor (Flathub)"
    )
    assert index.find_flatpak("org.gnome.TextEditor", remote="fedora").name == (
        "GNOME Text Editor (Fedora)"
    )
    assert index.find_flatpak("org.gnome.TextEditor.desktop", remote="fedora").name == (
        "GNOME Text Editor (Fedora)"
    )


def test_exact_candidate_release_notes(appstream_fixtures):
    index = build_index([CatalogFile(appstream_fixtures / "fedora.xml")], locale="C")
    firefox = index.find_rpm("firefox")[0]
    notes = notes_for_component(firefox, "133.0-1.fc45")
    assert notes["status"] == "ok"
    assert notes["version_mismatch"] is False
    assert notes["label"] == "Release notes"
    assert "Candidate notes with a link" in notes["text"]
    assert notes["url"] == "https://example.com/firefox/133"


def test_mismatch_is_labeled_with_other_version(appstream_fixtures):
    index = build_index([CatalogFile(appstream_fixtures / "mismatch.xml")], locale="C")
    component = index.find_flatpak("org.example.Mismatch")
    notes = notes_for_component(component, "1.6")
    assert notes["status"] == "ok"
    assert notes["version_mismatch"] is True
    assert "2.0" in notes["label"]
    assert "1.6" in notes["label"]
    assert notes["text"] == "Notes for two."


def test_exact_release_without_description_does_not_borrow(appstream_fixtures):
    index = build_index([CatalogFile(appstream_fixtures / "mismatch.xml")], locale="C")
    component = index.find_flatpak("org.example.ExactNoDescription")
    notes = notes_for_component(component, "1.5")
    assert notes["status"] == "no_notes"
    assert notes["text"] == ""
    assert notes["label"] == "No release notes available"


def test_no_notes_fallback(appstream_fixtures):
    index = build_index([CatalogFile(appstream_fixtures / "fedora.xml")], locale="C")
    component = index.find_rpm("no-notes")[0]
    notes = notes_for_component(component, "1.0")
    assert notes["status"] == "no_notes"
    assert notes["text"] == ""
    assert notes["label"] == "No release notes available"


def test_duplicate_ids_are_preserved(appstream_fixtures):
    index = build_index([CatalogFile(appstream_fixtures / "duplicate.xml")], locale="C")
    duplicates = [c for c in index.components if c.component_id == "org.dup.App"]
    assert len(duplicates) == 2
    assert {c.name for c in duplicates} == {"First", "Second"}


def test_index_cache_roundtrip_corruption_and_invalidation(fake_env, appstream_fixtures, tmp_path):
    cache_path = tmp_path / "index-cache.json"
    catalog = CatalogFile(appstream_fixtures / "fedora.xml")
    first = load_or_build_index(extra=[catalog], locale="C", cache_path=cache_path)
    assert first.cache_hit is False
    assert cache_path.exists()
    second = load_or_build_index(extra=[catalog], locale="C", cache_path=cache_path)
    assert second.cache_hit is True
    assert len(second.find_rpm("firefox")) == 1

    cache_path.write_text("{corrupt", encoding="utf-8")
    third = load_or_build_index(extra=[catalog], locale="C", cache_path=cache_path)
    assert third.cache_hit is False
    assert len(third.find_rpm("firefox")) == 1

    copied = tmp_path / "fedora.xml"
    copied.write_text((appstream_fixtures / "fedora.xml").read_text())
    copied_catalog = CatalogFile(copied)
    fourth = load_or_build_index(extra=[copied_catalog], locale="C", cache_path=cache_path)
    assert fourth.cache_hit is False
    os.utime(copied, (1, 1))
    fifth = load_or_build_index(extra=[copied_catalog], locale="C", cache_path=cache_path)
    assert fifth.cache_hit is False


def test_description_to_text_handles_lists_and_links():
    import xml.etree.ElementTree as ET

    elem = ET.fromstring(
        "<description><p>Hello &amp; welcome</p><ul><li>One</li><li>Two</li></ul>"
        "<p><a href='https://example.com'>Site</a></p></description>"
    )
    text = description_to_text(elem)
    assert "Hello & welcome" in text
    assert "• One" in text
    assert "• Two" in text
    assert "Site (https://example.com)" in text