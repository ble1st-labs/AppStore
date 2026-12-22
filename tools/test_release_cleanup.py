#!/usr/bin/env python3
"""Tests für den Veröffentlichen-Schritt in `.github/workflows/release.yml`.

Der Schritt lädt das APK physisch unter einem einmaligen Dateinamen hoch (kein
--clobber-Fenster: das alte gleichnamige APK darf erst entfernt werden, wenn der
neue Stand steht - ein #-Label würde den Asset-Namen nicht ändern), räumt danach
alle APKs aus demselben Release weg und wechselt erst dann auf den finalen Namen. Beides wird hier mit einem `gh`-Stub ausgeführt, damit Reihenfolge,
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
RUN_ID = "4242"
RUN_ATTEMPT = "3"
TMP_NAME = f"neu-{RUN_ID}-{RUN_ATTEMPT}-{APK_NAME}"

GH_STUB = """#!/usr/bin/env bash
set -uo pipefail
echo "$*" >> "$GH_LOG"
if [ "${1:-} ${2:-}" = "release list" ]; then
  if [ "${GH_LIST_FAILT:-0}" = "1" ]; then
    echo "Netzfehler beim Lesen der Releases" >&2
    exit 1
  fi
  [ -f "${GH_TAGS:-}" ] && cat "$GH_TAGS"
  exit 0
fi
if [ "${1:-} ${2:-}" = "release view" ]; then
  # '--json body': die Notizen stehen in 'body' (gh release view kennt kein
  # Feld 'notes'), deshalb erst nach 'body' scannen und erst danach in den
  # Assets-Zweig fallen.
  for arg in "$@"; do
    if [ "$arg" = "body" ] || [ "$arg" = "notes" ]; then
      [ -f "${GH_NOTEN:-}" ] && cat "$GH_NOTEN"
      exit 0
    fi
  done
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
                "GITHUB_RUN_ID": RUN_ID,
                "GITHUB_RUN_ATTEMPT": RUN_ATTEMPT,
                "RELEASE_VERSION_NAME": "0.1",
                "RELEASE_VERSION_CODE": "1",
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
        self.assertEqual([APK_NAME, "app-release.apk", TMP_NAME], self.deletes(aufrufe))
        self.assertEqual(2, len(self.uploads(aufrufe)))
        self.assertIn(TMP_NAME, self.uploads(aufrufe)[0],
                      "Erster Upload muss unter dem einmaligen Namen laufen")
        self.assertLess(aufrufe.index(self.uploads(aufrufe)[0]),
                        aufrufe.index(next(a for a in aufrufe if "delete-asset" in a)),
                        "Upload muss vor dem Aufraeumen passieren, sonst hat das Release kurz kein APK")
        # Erst wenn der neue Stand steht (unter TMP), wird das alte gleichnamige APK
        # entfernt - und erst danach auf den finalen Namen gewechselt.
        pos_tmp_upload = aufrufe.index(self.uploads(aufrufe)[0])
        pos_altes_apk = aufrufe.index(next(a for a in aufrufe if "delete-asset" in a and APK_NAME in a))
        pos_final_upload = aufrufe.index(self.uploads(aufrufe)[1])
        pos_tmp_delete = aufrufe.index(next(a for a in aufrufe if "delete-asset" in a and TMP_NAME in a))
        self.assertLess(pos_tmp_upload, pos_altes_apk)
        self.assertLess(pos_altes_apk, pos_final_upload)
        self.assertLess(pos_final_upload, pos_tmp_delete)
        self.assertNotIn("#", self.uploads(aufrufe)[1], "Finaler Upload traegt keine Umbenennung")
        self.assertNotIn("SHA256SUMS", self.uploads(aufrufe)[0],
                         "Checksummen laufen nur im Finalschritt - sonst schlagen sie am bestehenden Asset fehl")

    def test_ohne_fremdes_apk_wird_nichts_geloescht(self):
        ergebnis, aufrufe = self.run_step([APK_NAME, "SHA256SUMS"])
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        # Das alte gleichnamige APK und das temporaere fallen; Checksummen bleiben.
        self.assertEqual([APK_NAME, TMP_NAME], self.deletes(aufrufe))
        self.assertEqual(2, len(self.uploads(aufrufe)))

    def test_fehlende_assetliste_bricht_ab_und_loescht_nichts(self):
        ergebnis, aufrufe = self.run_step([APK_NAME, "app-release.apk"], view_fails=True)
        self.assertNotEqual(0, ergebnis.returncode)
        self.assertIn("nicht lesbar", ergebnis.stderr)
        self.assertEqual([], self.deletes(aufrufe))
        self.assertEqual(1, len(self.uploads(aufrufe)),
                         "Vor dem Abbruch steht nur der TMP-Upload - das alte APK ist noch da")

    def test_neues_release_wird_angelegt_statt_aufgeraeumt(self):
        ergebnis, aufrufe = self.run_step([], release_exists=False)
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual([], self.deletes(aufrufe))
        self.assertEqual([], self.uploads(aufrufe))
        self.assertTrue(any("release create v0.1" in a for a in aufrufe), aufrufe)

    def test_name_mit_leerzeichen_bleibt_ein_asset(self):
        ergebnis, aufrufe = self.run_step([APK_NAME, "mein apk-0.1.apk", "SHA256SUMS"])
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual([APK_NAME, "mein apk-0.1.apk", TMP_NAME], self.deletes(aufrufe))

    def test_sums_und_nicht_apk_assets_bleiben(self):
        ergebnis, aufrufe = self.run_step([APK_NAME, "mapping.txt", "SHA256SUMS"])
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual([APK_NAME, TMP_NAME], self.deletes(aufrufe))
        self.assertFalse(any("mapping.txt" in a for a in aufrufe if "delete-asset" in a))

    def test_nur_fremder_name_im_release_wird_ersetzt(self):
        ergebnis, aufrufe = self.run_step([APK_NAME], apk_name="app-release.apk")
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        tmp = TMP_NAME.replace(APK_NAME, "app-release.apk")
        self.assertEqual([APK_NAME, tmp], self.deletes(aufrufe))


VERSION_STEP = "Naechste Version bestimmen"


def version_script():
    with open(RELEASE_WORKFLOW, encoding="utf-8") as datei:
        doc = yaml.safe_load(datei)
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == VERSION_STEP:
                return step["run"]
    raise AssertionError(f"Schritt {VERSION_STEP} fehlt in release.yml")


class NaechsteVersionTest(unittest.TestCase):
    """Der Versionsschritt leitet die Release-Version ab, statt sie starr aus der
    build.gradle.kts zu lesen: ohne bisheriges Release die Basisversion, sonst die
    letzte Stelle des letzten Release-Tags hochgezaehlt und der versionCode aus den
    Notizen des letzten Releases um eins erhoeht. Ein Tag-Push gewinnt vor allem."""

    def run_version(self, tags="", noten="", tag_env="", basis="0.1", list_failt=False):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = os.path.join(tmp, "bin")
            os.makedirs(bin_dir)
            tags_datei = os.path.join(tmp, "tags.txt")
            noten_datei = os.path.join(tmp, "noten.txt")
            env_datei = os.path.join(tmp, "github.env")
            open(tags_datei, "w", encoding="utf-8").write(tags + ("\n" if tags else ""))
            open(noten_datei, "w", encoding="utf-8").write(noten)
            open(env_datei, "w", encoding="utf-8").close()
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
                "GH_TAGS": tags_datei,
                "GH_NOTEN": noten_datei,
                "GITHUB_ENV": env_datei,
                "GITHUB_REPOSITORY": "ble1st-labs/AppStore",
                "TAG": tag_env,
                "BASIS_VERSION": basis,
                "GH_LIST_FAILT": "1" if list_failt else "0",
            })
            ergebnis = subprocess.run(  # nosec
                ["bash", "-c", version_script()],
                cwd=tmp, env=umgebung, capture_output=True, text=True,
            )
            with open(env_datei, encoding="utf-8") as f:
                env = dict(zeile.split("=", 1) for zeile in f.read().splitlines() if "=" in zeile)
            return ergebnis, env

    def test_ohne_release_gilt_die_basisversion(self):
        ergebnis, env = self.run_version()
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual("0.1", env["RELEASE_VERSION_NAME"])
        self.assertEqual("1", env["RELEASE_VERSION_CODE"])

    def test_letztes_release_wird_hochgezaehlt(self):
        noten = "Signierter Release-Build aus der CI: Version 0.1 (versionCode 7), Commit abc."
        ergebnis, env = self.run_version(tags="v0.1", noten=noten)
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual("0.2", env["RELEASE_VERSION_NAME"])
        self.assertEqual("8", env["RELEASE_VERSION_CODE"])

    def test_dreistellige_version_zaehlt_die_letzte_stelle(self):
        ergebnis, env = self.run_version(tags="v1.2.3", noten="(versionCode 41)")
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual("1.2.4", env["RELEASE_VERSION_NAME"])
        self.assertEqual("42", env["RELEASE_VERSION_CODE"])

    def test_tag_push_gewinnt(self):
        ergebnis, env = self.run_version(tags="v0.1", noten="(versionCode 7)", tag_env="v2.0")
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual("2.0", env["RELEASE_VERSION_NAME"])
        self.assertEqual("8", env["RELEASE_VERSION_CODE"])

    def test_tag_mit_sonderzeichen_bereinigt_den_dateinamen(self):
        # Codacy-Haertung: Ein Tag darf '/' und '#' enthalten - im Dateinamen
        # waere '/' ein Pfad und '#' ein Upload-Label. Tag, Titel und Notizen
        # nutzen weiter die Original-Version.
        ergebnis, env = self.run_version(tag_env="v0.2/beta#1")
        self.assertEqual(0, ergebnis.returncode, ergebnis.stderr)
        self.assertEqual("0.2/beta#1", env["RELEASE_VERSION_NAME"])
        self.assertEqual("0.2-beta-1", env["DATEI_VERSION"])

    def test_notiz_ohne_versioncode_bricht_ab(self):
        # Codacy-Haertung: Bei vorhandenem Vorrelease darf ein unlesbarer
        # versionCode nicht still auf 1 zurueckfallen (nicht-monoton).
        ergebnis, env = self.run_version(tags="v0.1", noten="Notizen ohne Code")
        self.assertNotEqual(0, ergebnis.returncode)
        self.assertNotIn("RELEASE_VERSION_NAME", env)
        self.assertNotIn("RELEASE_VERSION_CODE", env)

    def test_ungueltiger_letzter_marker_bricht_ab(self):
        # Codacy-Haertung: Zaehlt das LETZTE Vorkommen des Markers, nicht das
        # letzte gueltige - ein ungueltiger spaeterer Marker darf nicht still
        # durch einen aelteren ersetzt werden.
        ergebnis, env = self.run_version(
            tags="v0.1", noten="versionCode 41 und spaeter versionCode abc")
        self.assertNotEqual(0, ergebnis.returncode)
        self.assertNotIn("RELEASE_VERSION_NAME", env)
        self.assertNotIn("RELEASE_VERSION_CODE", env)

    def test_notiz_mit_fremder_zahl_ohne_marker_bricht_ab(self):
        # Codacy-Haertung: Eine beliebige Zahl ohne 'versionCode'-Marker (etwa
        # eine Jahreszahl) darf nicht als versionCode durchgehen.
        ergebnis, env = self.run_version(tags="v0.1", noten="2026: Release ohne Marker")
        self.assertNotEqual(0, ergebnis.returncode)
        self.assertNotIn("RELEASE_VERSION_NAME", env)
        self.assertNotIn("RELEASE_VERSION_CODE", env)

    def test_abruffehler_der_historie_bricht_ab(self):
        # Codacy-Haertung: Ein API-Fehler ist kein Erstrelease, sonst koennte
        # ein bereits benutzter Tag erneut gewaehlt werden.
        ergebnis, env = self.run_version(list_failt=True)
        self.assertNotEqual(0, ergebnis.returncode)
        self.assertNotIn("RELEASE_VERSION_NAME", env)
        self.assertNotIn("RELEASE_VERSION_CODE", env)


if __name__ == "__main__":
    unittest.main()
