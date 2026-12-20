#!/usr/bin/env python3
"""Tests für den Veröffentlichen-Schritt in `.github/workflows/release.yml`.

Der Schritt lädt das APK hoch und räumt danach fremd benannte APKs aus demselben
Release weg. Beides wird hier mit einem `gh`-Stub ausgeführt, damit Reihenfolge,
Namensbehandlung und Fehlerfälle ohne Netz und ohne echtes Release geprüft sind.

Aufruf: python3 -m unittest discover -s tools -p 'test_*.py'   (aus dem Repo-Wurzelverzeichnis)
"""
import os
import subprocess  # nosec B404 - der Workflow-Schritt wird bewusst als Shell ausgefuehrt
import tempfile
import unittest

import yaml

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(TOOLS_DIR)
RELEASE_WORKFLOW = os.path.join(REPO_DIR, ".github/workflows/release.yml")
PUBLISH_STEP = "GitHub-Release veroeffentlichen"
APK_NAME = "appstore-0.1.apk"

GH_STUB = """#!/usr/bin/env bash
set -uo pipefail
echo "$*" >> "$GH_LOG"
if [ "${1:-} ${2:-}" = "release view" ]; then
  for arg in "$@"; do
    if [ "$arg" = "--json" ]; then
      if [ "${GH_VIEW_FAILT:-0}" = "1" ]; then
        echo "Netzfehler beim Lesen der Assets" >&2
        exit 1
      fi
      cat "$GH_ASSETS"
      exit 0
    fi
  done
  [ "${GH_RELEASE_EXISTS:-1}" = "1" ] || exit 1
  echo "Release vorhanden"
  exit 0
fi
exit 0
"""


def publish_script():
    with open(RELEASE_WORKFLOW, encoding="utf-8") as datei:
        doc = yaml.safe_load(datei)
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == PUBLISH_STEP:
                return step["run"]
    raise AssertionError(f"Schritt {PUBLISH_STEP} fehlt in release.yml")


class ReleaseCleanupTest(unittest.TestCase):
    maxDiff = None

    def run_step(self, assets, view_fails=False, release_exists=True, apk_name=APK_NAME):
        """Führt den Schritt in einer Wegwerf-Umgebung mit `gh`-Stub aus."""
        with tempfile.TemporaryDirectory() as tmp:
            work = os.path.join(tmp, "work")
            bin_dir = os.path.join(tmp, "bin")
            ausgabe = os.path.join(work, "app/build/outputs/apk/release")
            os.makedirs(bin_dir)
            os.makedirs(ausgabe)
            with open(os.path.join(work, "app/build.gradle.kts"), "w", encoding="utf-8") as f:
                f.write('android {\n    versionCode = 1\n    versionName = "0.1"\n}\n')
            with open(os.path.join(ausgabe, apk_name), "wb") as f:
                f.write(b"apk")
            with open(os.path.join(ausgabe, "SHA256SUMS"), "w", encoding="utf-8") as f:
                f.write(f"0  {apk_name}\n")
            assets_datei = os.path.join(tmp, "assets.txt")
            with open(assets_datei, "w", encoding="utf-8") as f:
                f.write("\n".join(assets) + "\n")
            log = os.path.join(tmp, "gh.log")
            open(log, "w", encoding="utf-8").close()
            gh = os.path.join(bin_dir, "gh")
            with open(gh, "w", encoding="utf-8") as f:
                f.write(GH_STUB)
            os.chmod(gh, 0o500)

            umgebung = dict(os.environ)
            umgebung.update({
                "PATH": bin_dir + os.pathsep + umgebung.get("PATH", ""),
                "GH_LOG": log,
                "GH_ASSETS": assets_datei,
                "GH_VIEW_FAILT": "1" if view_fails else "0",
                "GH_RELEASE_EXISTS": "1" if release_exists else "0",
                "TAG": "",
                "GITHUB_SHA": "abc123",
                "GITHUB_REPOSITORY": "ble1st-labs/AppStore",
            })
            skript = publish_script()
            ergebnis = subprocess.run(  # nosec
                ["bash", "-c", skript],
                cwd=work, env=umgebung, capture_output=True, text=True,
            )
            with open(log, encoding="utf-8") as f:
                aufrufe = [zeile for zeile in f.read().splitlines() if zeile.strip()]
            return ergebnis, aufrufe

    def deletes(self, aufrufe):
        """Liest aus `gh release delete-asset <tag> <name> --yes` den Asset-Namen.

        Der Stub protokolliert `$*`, also werden die uebrigen Felder wieder
        zusammengesetzt: Namen duerfen Leerzeichen enthalten.
        """
        namen = []
        for aufruf in aufrufe:
            teile = aufruf.split()
            if len(teile) < 4 or teile[:2] != ["release", "delete-asset"]:
                continue
            rest = teile[3:-1] if teile[-1] == "--yes" else teile[3:]
            namen.append(" ".join(rest))
        return namen

    def uploads(self, aufrufe):
        return [a for a in aufrufe if "release upload" in a]

    def test_fremdes_apk_wird_nach_dem_upload_entfernt(self):
        ergebnis, aufrufe = self.run_step([APK_NAME, "app-release.apk", "SHA256SUMS"])
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual(["app-release.apk"], self.deletes(aufrufe))
        self.assertEqual(1, len(self.uploads(aufrufe)))
        self.assertLess(aufrufe.index(self.uploads(aufrufe)[0]),
                        aufrufe.index(next(a for a in aufrufe if "delete-asset" in a)),
                        "Upload muss vor dem Aufraeumen passieren, sonst hat das Release kurz kein APK")

    def test_ohne_fremdes_apk_wird_nichts_geloescht(self):
        ergebnis, aufrufe = self.run_step([APK_NAME, "SHA256SUMS"])
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual([], self.deletes(aufrufe))
        self.assertEqual(1, len(self.uploads(aufrufe)))

    def test_fehlende_assetliste_bricht_ab_und_loescht_nichts(self):
        ergebnis, aufrufe = self.run_step([APK_NAME, "app-release.apk"], view_fails=True)
        self.assertNotEqual(0, ergebnis.returncode)
        self.assertIn("nicht lesbar", ergebnis.stderr)
        self.assertEqual([], self.deletes(aufrufe))

    def test_neues_release_wird_angelegt_statt_aufgeraeumt(self):
        ergebnis, aufrufe = self.run_step([], release_exists=False)
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual([], self.deletes(aufrufe))
        self.assertEqual([], self.uploads(aufrufe))
        self.assertTrue(any("release create v0.1" in a for a in aufrufe), aufrufe)

    def test_name_mit_leerzeichen_bleibt_ein_asset(self):
        ergebnis, aufrufe = self.run_step([APK_NAME, "mein apk-0.1.apk", "SHA256SUMS"])
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual(["mein apk-0.1.apk"], self.deletes(aufrufe))

    def test_sums_und_nicht_apk_assets_bleiben(self):
        ergebnis, aufrufe = self.run_step([APK_NAME, "mapping.txt", "SHA256SUMS"])
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual([], self.deletes(aufrufe))

    def test_nur_fremder_name_im_release_wird_ersetzt(self):
        ergebnis, aufrufe = self.run_step([APK_NAME], apk_name="app-release.apk")
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual([APK_NAME], self.deletes(aufrufe))


if __name__ == "__main__":
    unittest.main()
