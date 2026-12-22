#!/usr/bin/env python3
"""Tests für catalog_tool.py: Zieldatei, Signatur-Policy und der Katalog-Bau ohne Netz.

Aufruf: python3 -m unittest discover -s tools -p 'test_*.py'   (aus dem Repo-Wurzelverzeichnis)
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import catalog_tool  # noqa: E402  (Pfad muss vor dem Import stehen)

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(TOOLS_DIR)
KOTLIN_TARGETS = os.path.join(REPO_DIR, "app/src/main/java/de/ble1st/appstore/data/InstallTargets.kt")
MANIFEST = os.path.join(REPO_DIR, "app/src/main/AndroidManifest.xml")

APPSTORE_SIGNER = "ab" * 32
ANDERER_SIGNER = "cd" * 32
KOTLIN_TARGET = re.compile(
    r'InstallTarget\("([^"]+)", "([^"]+)", "([^"]+)", "([^"]+)", SignerSource\.(APPSTORE|PINNED)'
)


@contextlib.contextmanager
def still():
    """Schluckt die Fortschrittsausgaben der Werkzeugbefehle."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        yield


def run_cli(*argv):
    """Ruft die Kommandozeile wie ein Aufrufer auf (ohne Prozessstart)."""
    with mock.patch.object(sys, "argv", ["catalog_tool.py", *argv]), still():
        catalog_tool.main()


def kotlin_targets():
    with open(KOTLIN_TARGETS, encoding="utf-8") as f:
        text = f.read()
    found = [dict(zip(["id", "displayName", "packageName", "repository", "signer"], match.groups()))
             for match in KOTLIN_TARGET.finditer(text)]
    pin = re.search(r'const val VIGIL_SIGNER_SHA256 = "([0-9a-f]{64})"', text)
    return found, (pin.group(1) if pin else None)


def ziel(target_id):
    return next(t for t in catalog_tool.load_targets() if t["id"] == target_id)


def metadata(target, signer):
    return {"packageName": target["packageName"], "versionCode": 42, "versionName": "4.2",
            "signerSha256": signer}


class ZielDateiTest(unittest.TestCase):
    def test_zieldatei_ist_lesbar_und_vollstaendig(self):
        targets = catalog_tool.load_targets()
        self.assertEqual(9, len(targets))
        self.assertEqual(["vigil"], [t["id"] for t in targets if t["signer"] != "appstore"])
        for target in targets:
            self.assertIn(target["source"], ("release", "artifact"))
            self.assertIn("/", target["repository"])

    def test_zieldatei_stimmt_mit_der_app_ueberein(self):
        targets, vigil_pin = kotlin_targets()
        self.assertEqual(9, len(targets), "InstallTargets.kt nicht lesbar?")
        self.assertIsNotNone(vigil_pin, "VIGIL_SIGNER_SHA256 fehlt in InstallTargets.kt")
        by_package = {t["packageName"]: t for t in catalog_tool.load_targets()}
        self.assertEqual({t["packageName"] for t in targets}, set(by_package))
        for target in targets:
            catalog_target = by_package[target["packageName"]]
            self.assertEqual(target["id"], catalog_target["id"])
            self.assertEqual(target["displayName"], catalog_target["displayName"])
            self.assertEqual(target["repository"], catalog_target["repository"])
        vigil = by_package["de.ble1st.vigil"]
        self.assertEqual(vigil_pin, vigil["signer"], "Vigil-Pin in JSON und Kotlin weichen ab")
        suits = [t for t in by_package.values() if t["signer"] == "appstore"]
        self.assertEqual(8, len(suits), "Alle Ziele außer Vigil teilen den Store-Schlüssel")

    def test_alle_ziele_sind_im_manifest_sichtbar(self):
        with open(MANIFEST, encoding="utf-8") as f:
            manifest = f.read()
        for target in catalog_tool.load_targets():
            self.assertIn(f'android:name="{target["packageName"]}"', manifest,
                          f'{target["packageName"]} fehlt in <queries>')

    def test_kaputte_zieldatei_wird_abgelehnt(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump({"formatVersion": 1, "targets": [{"id": "x"}]}, f)
            path = f.name
        try:
            with self.assertRaises(SystemExit):
                catalog_tool.load_targets(path)
        finally:
            os.unlink(path)


class FingerabdruckTest(unittest.TestCase):
    def test_schreibweise_und_doppelpunkte(self):
        self.assertEqual(APPSTORE_SIGNER, catalog_tool.normalize_hex(APPSTORE_SIGNER.upper()))
        mit_doppelpunkten = ":".join(APPSTORE_SIGNER[i:i + 2] for i in range(0, 64, 2))
        self.assertEqual(APPSTORE_SIGNER, catalog_tool.normalize_hex(mit_doppelpunkten))

    def test_ungueltige_werte(self):
        for value in ["", "abc", None, "z" * 64, "a" * 63]:
            self.assertIsNone(catalog_tool.normalize_hex(value))

    def test_ohne_store_fingerabdruck_bleibt_der_erwartungswert_offen(self):
        self.assertIsNone(catalog_tool.expected_signer(ziel("galerie"), ""))
        self.assertEqual(APPSTORE_SIGNER,
                         catalog_tool.expected_signer(ziel("galerie"), APPSTORE_SIGNER))

    def test_vigil_pin_gilt_ohne_store_fingerabdruck(self):
        vigil = ziel("vigil")
        self.assertEqual(vigil["signer"], catalog_tool.expected_signer(vigil, ""))


class EintragTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.apk = os.path.join(self.dir, "app.apk")
        with open(self.apk, "wb") as f:
            f.write(b"kein echtes APK, nur Bytes")

    def test_suite_app_mit_store_signatur(self):
        suite = ziel("galerie")
        entry, file_name = catalog_tool.build_entry(
            suite, self.apk, "https://beispiel.de/appstore/apk", APPSTORE_SIGNER,
            metadata=metadata(suite, APPSTORE_SIGNER), changelog="## 1.2\n- neu")
        self.assertEqual("galerie-42.apk", file_name)
        self.assertEqual("https://beispiel.de/appstore/apk/galerie-42.apk", entry["downloadUrl"])
        self.assertEqual(os.path.getsize(self.apk), entry["sizeBytes"])
        self.assertEqual(APPSTORE_SIGNER, entry["signerSha256"])
        self.assertEqual("## 1.2\n- neu", entry["changelog"])

    def test_vigil_mit_eigener_signatur_ist_erlaubt(self):
        vigil = ziel("vigil")
        entry, _ = catalog_tool.build_entry(
            vigil, self.apk, "https://beispiel.de/appstore/apk/", APPSTORE_SIGNER,
            metadata=metadata(vigil, vigil["signer"]))
        self.assertEqual(vigil["signer"], entry["signerSha256"])

    def test_vigil_mit_store_signatur_wird_abgelehnt(self):
        with self.assertRaises(SystemExit):
            catalog_tool.build_entry(
                ziel("vigil"), self.apk, "https://beispiel.de/apk", APPSTORE_SIGNER,
                metadata=metadata(ziel("vigil"), APPSTORE_SIGNER))

    def test_suite_app_mit_fremder_signatur_wird_abgelehnt(self):
        suite = ziel("galerie")
        with self.assertRaises(SystemExit):
            catalog_tool.build_entry(suite, self.apk, "https://beispiel.de/apk", APPSTORE_SIGNER,
                                     metadata=metadata(suite, ANDERER_SIGNER))

    def test_falsches_paket_wird_abgelehnt(self):
        suite = ziel("galerie")
        with self.assertRaises(SystemExit):
            catalog_tool.build_entry(
                suite, self.apk, "https://beispiel.de/apk", APPSTORE_SIGNER,
                metadata={"packageName": "de.fremd.app", "versionCode": 1, "versionName": "1",
                          "signerSha256": APPSTORE_SIGNER})

    def test_changelog_wird_begrenzt(self):
        suite = ziel("galerie")
        entry, _ = catalog_tool.build_entry(
            suite, self.apk, "https://beispiel.de/apk", APPSTORE_SIGNER,
            metadata=metadata(suite, APPSTORE_SIGNER), changelog="x" * 30000)
        self.assertEqual(20000, len(entry["changelog"]))


class EintragAdresseTest(unittest.TestCase):
    def setUp(self):
        self.apk = os.path.join(tempfile.mkdtemp(), "app.apk")
        with open(self.apk, "wb") as f:
            f.write(b"bytes")
        self.suite = ziel("galerie")

    def test_release_adresse_wird_ohne_apk_url_benutzt(self):
        entry, file_name = catalog_tool.build_entry(
            self.suite, self.apk, None, APPSTORE_SIGNER,
            metadata=metadata(self.suite, APPSTORE_SIGNER),
            download_url="https://github.com/ble1st-labs/Galerie/releases/download/v0.1/galerie.apk")
        self.assertIsNone(file_name, "ohne --apk-url wird nichts kopiert")
        self.assertEqual("https://github.com/ble1st-labs/Galerie/releases/download/v0.1/galerie.apk",
                         entry["downloadUrl"])

    def test_ohne_adresse_wird_abgelehnt(self):
        with self.assertRaises(SystemExit):
            catalog_tool.build_entry(self.suite, self.apk, None, APPSTORE_SIGNER,
                                     metadata=metadata(self.suite, APPSTORE_SIGNER))


class ApkWahlTest(unittest.TestCase):
    def test_keine_apk(self):
        self.assertIsNone(catalog_tool.pick_apk(tempfile.mkdtemp()))

    def test_genau_eine_apk(self):
        directory = tempfile.mkdtemp()
        path = os.path.join(directory, "galerie.apk")
        open(path, "wb").close()
        self.assertEqual(path, catalog_tool.pick_apk(directory))

    def test_mehrere_apks_werden_abgelehnt(self):
        directory = tempfile.mkdtemp()
        for name in ("a.apk", "b.apk"):
            open(os.path.join(directory, name), "wb").close()
        with self.assertRaises(SystemExit):
            catalog_tool.pick_apk(directory)


class SyncBasis:
    """Gemeinsamer Aufbau: Schlüssel, Arbeitsverzeichnis und gestubbte Repos."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.work = os.path.join(self.dir, "work")
        self.catalog = os.path.join(self.dir, "katalog", "catalog.json")
        self.key = os.path.join(self.dir, "catalog.pem")
        os.makedirs(self.work)
        os.makedirs(os.path.dirname(self.catalog))
        run_cli("keygen", "--out-private", self.key)

        self.targets = {t["id"]: t for t in catalog_tool.load_targets()}
        self.apks = {}
        for target_id in ("galerie", "kalender", "vigil"):
            path = os.path.join(self.dir, f"{target_id}.apk")
            with open(path, "wb") as f:
                f.write(f"APK-Bytes für {target_id}".encode())
            self.apks[target_id] = path

    def stub_metadata(self, apk_path):
        target = self.targets[os.path.basename(apk_path).split(".")[0]]
        signer = APPSTORE_SIGNER if target["signer"] == "appstore" else target["signer"]
        return metadata(target, signer)

    def lese_katalog(self):
        with open(self.catalog, encoding="utf-8") as f:
            return json.load(f)


class SyncTest(SyncBasis, unittest.TestCase):
    def sync(self, *extra):
        run_cli("sync", "--catalog", self.catalog,
                "--apk-url", "https://beispiel.de/appstore/apk",
                "--appstore-signer", APPSTORE_SIGNER, "--workdir", self.work, *extra)

    def test_sync_schreibt_signiert_und_prueft(self):
        def fake_artifact(target, dest):
            return self.apks[target["id"]], "", None

        def fake_release(target, dest):
            return (self.apks[target["id"]], "## 1.0\n- erstes Release",
                    "https://github.com/ble1st-labs/vigil/releases/download/v1.0/vigil.apk")

        with mock.patch.object(catalog_tool, "apk_metadata", self.stub_metadata), \
                mock.patch.object(catalog_tool, "fetch_artifact_apk", fake_artifact), \
                mock.patch.object(catalog_tool, "fetch_release_apk", fake_release):
            self.sync("--private", self.key, "--only", "galerie,vigil")

        catalog = self.lese_katalog()
        catalog_tool.validate(catalog)
        self.assertEqual(2, len(catalog["apps"]))
        by_id = {app["id"]: app for app in catalog["apps"]}
        self.assertEqual("https://beispiel.de/appstore/apk/galerie-42.apk",
                         by_id["galerie"]["downloadUrl"])
        self.assertEqual(APPSTORE_SIGNER, by_id["galerie"]["signerSha256"])
        self.assertEqual(self.targets["vigil"]["signer"], by_id["vigil"]["signerSha256"])
        self.assertEqual("## 1.0\n- erstes Release", by_id["vigil"]["changelog"])
        for name in ("galerie-42.apk", "vigil-42.apk"):
            self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(self.catalog), "apk", name)))

        with open(self.catalog + ".sig", encoding="utf-8") as f:
            self.assertEqual(64, len(catalog_tool.base64.b64decode(f.read().strip())))
        public = catalog_tool.public_b64(catalog_tool.load_private(self.key))
        run_cli("verify", "--pubkey", public, self.catalog)

    def test_sync_lehnt_http_ab(self):
        with self.assertRaises(SystemExit):
            run_cli("sync", "--catalog", self.catalog, "--apk-url", "http://beispiel.de/apk",
                    "--appstore-signer", APPSTORE_SIGNER, "--workdir", self.work,
                    "--only", "galerie")

    def test_sync_meldet_unbekanntes_ziel(self):
        with self.assertRaises(SystemExit):
            self.sync("--only", "gibtsnicht")

    def test_fehlendes_ziel_bricht_ohne_skip_missing_ab(self):
        with mock.patch.object(catalog_tool, "fetch_release_apk", lambda t, d: (None, "", None)):
            with self.assertRaises(SystemExit):
                self.sync("--only", "galerie")


class SyncOhneSecretsTest(SyncBasis, unittest.TestCase):
    """Der Lauf muss ohne SUITE_TOKEN, APPSTORE_SIGNER_SHA256 und --apk-url funktionieren."""

    def sync(self, *extra):
        with mock.patch.object(catalog_tool, "apk_metadata", self.stub_metadata), \
                mock.patch.object(catalog_tool, "fetch_artifact_apk", self.fake_artifact), \
                mock.patch.object(catalog_tool, "fetch_release_apk", self.fake_release):
            run_cli("sync", "--catalog", self.catalog, "--workdir", self.work, *extra)

    def fake_artifact(self, target, dest):
        return self.apks[target["id"]], "", \
            f"https://beispiel.de/apk/{target['id']}.apk"

    def fake_release(self, target, dest):
        return (self.apks[target["id"]], "",
                f"https://github.com/{target['repository']}/releases/download/v0.1/{target['id']}.apk")

    def test_ohne_store_fingerabdruck_und_ohne_apk_url(self):
        with mock.patch.dict(os.environ, {"APPSTORE_SIGNER_SHA256": ""}):
            self.sync("--only", "galerie,vigil")
        catalog = self.lese_katalog()
        catalog_tool.validate(catalog)
        by_id = {app["id"]: app for app in catalog["apps"]}
        self.assertEqual("https://github.com/ble1st-labs/Galerie/releases/download/v0.1/galerie.apk",
                         by_id["galerie"]["downloadUrl"])
        self.assertFalse(os.path.isdir(os.path.join(os.path.dirname(self.catalog), "apk")),
                         "ohne --apk-url wird nichts kopiert")
        self.assertFalse(os.path.exists(self.catalog + ".sig"), "ohne --private unsigniert")

    def test_unterschiedliche_suite_signierer_werden_abgelehnt(self):
        def zweite_signatur(apk_path):
            info = self.stub_metadata(apk_path)
            if apk_path.endswith("kalender.apk"):
                info["signerSha256"] = ANDERER_SIGNER
            return info

        with mock.patch.object(catalog_tool, "apk_metadata", zweite_signatur), \
                mock.patch.object(catalog_tool, "fetch_release_apk", self.fake_release):
            with mock.patch.dict(os.environ, {"APPSTORE_SIGNER_SHA256": ""}):
                with self.assertRaises(SystemExit):
                    run_cli("sync", "--catalog", self.catalog, "--workdir", self.work,
                            "--only", "galerie,kalender")

    def test_skip_missing_ueberspringt_ziel(self):
        def nur_galerie(target, dest):
            if target["id"] == "kalender":
                return None, "", None
            return self.fake_release(target, dest)

        with mock.patch.object(catalog_tool, "apk_metadata", self.stub_metadata), \
                mock.patch.object(catalog_tool, "fetch_release_apk", nur_galerie), \
                mock.patch.dict(os.environ, {"APPSTORE_SIGNER_SHA256": APPSTORE_SIGNER}):
            run_cli("sync", "--catalog", self.catalog, "--workdir", self.work,
                    "--only", "galerie,kalender", "--skip-missing")
        catalog = self.lese_katalog()
        self.assertEqual(["galerie"], [app["id"] for app in catalog["apps"]])


class SignaturTest(unittest.TestCase):
    def test_signieren_und_pruefen(self):
        directory = tempfile.mkdtemp()
        key = os.path.join(directory, "k.pem")
        catalog = os.path.join(directory, "catalog.json")
        run_cli("keygen", "--out-private", key)
        with open(catalog, "w", encoding="utf-8") as f:
            json.dump({"formatVersion": 1, "timestamp": 1, "apps": []}, f)
        run_cli("sign", "--private", key, catalog)
        public = catalog_tool.public_b64(catalog_tool.load_private(key))
        run_cli("verify", "--pubkey", public, catalog)

        with open(catalog, "a", encoding="utf-8") as f:
            f.write(" ")
        with self.assertRaises(SystemExit):
            run_cli("verify", "--pubkey", public, catalog)


if __name__ == "__main__":
    unittest.main()
