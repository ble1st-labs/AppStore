package de.ble1st.appstore

import de.ble1st.appstore.data.GitHubReleases
import de.ble1st.appstore.data.InstallTargetPolicy
import de.ble1st.appstore.data.InstallTargets
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Gemeinsame Vorlagen für die Release-Quelle: Antworten von `/releases/latest` und die Ziele,
 * gegen die geparst wird. Zwei Testklassen teilen sie, damit keine Klasse zu viele Funktionen hat.
 */
private object ReleaseFixtures {
    const val APK_URL = "https://github.com/ble1st-labs/Galerie/releases/download/v0.1/app-release.apk"
    const val STORE_SIGNER = "abababababababababababababababababababababababababababababababab"

    val galerie = InstallTargets.forPackage("de.ble1st.galerie")
        ?: error("Galerie fehlt in InstallTargets")
    val vigil = InstallTargets.forPackage("de.ble1st.vigil")
        ?: error("Vigil fehlt in InstallTargets")
    val netzwerkzeug = InstallTargets.forPackage("de.ble1st.netzwerkzeug")
        ?: error("Netzwerkzeug fehlt in InstallTargets")

    fun asset(
        name: String = "app-release.apk",
        digest: String? = "sha256:" + "ef".repeat(32),
        size: Long = 2_621_582,
        url: String = APK_URL,
        external: Boolean = false,
    ): String {
        val digestFeld = if (digest == null) "" else """"digest": "$digest","""
        val externFeld = if (external) """"external": true,""" else ""
        return """{"name": "$name", $digestFeld $externFeld "size": $size, "browser_download_url": "$url"}"""
    }

    fun json(
        draft: Boolean = false,
        prerelease: Boolean = false,
        tag: String = "v0.1",
        assets: List<String> = listOf(asset()),
        body: String = "Signierter Release-Build aus der CI: Version 0.1 (versionCode 1), Commit abc123.",
    ): String = """{"tag_name": "$tag", "draft": $draft, "prerelease": $prerelease,
        "body": "$body", "assets": [${assets.joinToString(",")}]}"""
}

/**
 * Die Release-Quelle: Aus der Antwort von `/releases/latest` muss ein Eintrag werden, der genauso
 * streng geprüft ist wie ein Katalog-Eintrag – mit SHA-256, Größe und dem erwarteten Signierer.
 */
class GitHubReleasesTest {
    private val galerie = ReleaseFixtures.galerie
    private val vigil = ReleaseFixtures.vigil
    private val netzwerkzeug = ReleaseFixtures.netzwerkzeug
    private val appStoreSigner = ReleaseFixtures.STORE_SIGNER

    @Test
    fun `gueltiges Release wird zum Eintrag`() {
        val lookup = GitHubReleases.parse(galerie, appStoreSigner, ReleaseFixtures.json())
        val entry = lookup.entry ?: error("kein Eintrag: ${lookup.reason}")
        assertEquals(galerie.id, entry.id)
        assertEquals(galerie.packageName, entry.packageName)
        assertEquals("0.1", entry.versionName)
        assertEquals(1L, entry.versionCode)
        assertEquals(2_621_582L, entry.sizeBytes)
        assertEquals("ef".repeat(32), entry.sha256)
        assertEquals(ReleaseFixtures.APK_URL, entry.downloadUrl)
        assertEquals(appStoreSigner, entry.signerSha256)
        assertTrue(entry.changelog.contains("versionCode 1"))
    }

    @Test
    fun `Vigil bekommt seinen Pin statt des Store-Zertifikats`() {
        val lookup = GitHubReleases.parse(vigil, appStoreSigner, ReleaseFixtures.json())
        assertEquals(InstallTargets.VIGIL_SIGNER_SHA256, lookup.entry?.signerSha256)
        assertFalse(lookup.entry!!.signerSha256 == appStoreSigner)
        assertNull(InstallTargetPolicy.rejectionFor(lookup.entry!!, appStoreSigner))
    }

    @Test
    fun `umbenanntes Asset neben Beidateien wird angenommen`() {
        val release = ReleaseFixtures.json(
            assets = listOf(
                ReleaseFixtures.asset(
                    name = "galerie-0.1.apk",
                    url = "https://github.com/ble1st-labs/Galerie/releases/download/v0.1/galerie-0.1.apk",
                ),
                ReleaseFixtures.asset(name = "mapping.txt", digest = null),
            ),
        )
        val entry = GitHubReleases.parse(galerie, appStoreSigner, release).entry ?: error("kein Eintrag")
        assertEquals(
            "https://github.com/ble1st-labs/Galerie/releases/download/v0.1/galerie-0.1.apk",
            entry.downloadUrl,
        )
    }

    @Test
    fun `altes app-release-APK neben dem neuen Namen wird ignoriert`() {
        val basis = "https://github.com/ble1st-labs/Netzwerkzeug/releases/download/v0.1/"
        val neuerName = "netzwerkzeug-0.1.apk"
        val release = ReleaseFixtures.json(
            assets = listOf(
                ReleaseFixtures.asset(
                    name = "app-release.apk",
                    digest = "sha256:" + "11".repeat(32),
                    url = basis + "app-release.apk",
                ),
                ReleaseFixtures.asset(name = neuerName, url = basis + neuerName),
            ),
        )
        val entry = GitHubReleases.parse(netzwerkzeug, appStoreSigner, release).entry ?: error("kein Eintrag")
        assertEquals("ef".repeat(32), entry.sha256)
        assertTrue(entry.downloadUrl.endsWith(neuerName))
    }

    @Test
    fun `fehlender Versionscode bleibt unbekannt statt zu raten`() {
        val ohneCode = ReleaseFixtures.json(body = "Nur ein Text ohne Angabe.")
        assertEquals(0L, GitHubReleases.parse(galerie, appStoreSigner, ohneCode).entry?.versionCode)
        assertEquals(7L, GitHubReleases.versionCodeFrom("Version 1.0 (versionCode 7), Commit x"))
        assertEquals(0L, GitHubReleases.versionCodeFrom("(versionCode 0)"))
    }

    @Test
    fun `Tag wird zur Version`() {
        assertEquals("0.1", GitHubReleases.versionFromTag("v0.1"))
        assertEquals("1.2.11", GitHubReleases.versionFromTag("v1.2.11"))
        assertEquals("nightly", GitHubReleases.versionFromTag("nightly"))
        assertEquals(
            "https://api.github.com/repos/ble1st-labs/Galerie/releases/latest",
            GitHubReleases.apiUrl("ble1st-labs/Galerie"),
        )
    }
}

/** Alles, was die Release-Quelle ablehnen muss – ohne Eintrag und mit Begründung. */
class GitHubReleasesAblehnungTest {
    private val galerie = ReleaseFixtures.galerie
    private val appStoreSigner = ReleaseFixtures.STORE_SIGNER

    @Test
    fun `Entwurf und Vorabversion werden abgelehnt`() {
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, ReleaseFixtures.json(draft = true)).entry)
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, ReleaseFixtures.json(prerelease = true)).entry)
    }

    @Test
    fun `Asset ohne sha256-Digest wird abgelehnt`() {
        val assets = listOf(ReleaseFixtures.asset(digest = null))
        val lookup = GitHubReleases.parse(galerie, appStoreSigner, ReleaseFixtures.json(assets = assets))
        assertNull(lookup.entry)
        assertTrue(lookup.reason.contains("Digest"))
    }

    @Test
    fun `http-Adresse und fremdes Format werden abgelehnt`() {
        val unsicher = ReleaseFixtures.json(
            assets = listOf(ReleaseFixtures.asset(url = "http://beispiel.de/app.apk")),
        )
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, unsicher).entry)
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, "kein json").entry)
    }

    @Test
    fun `mehrere oder fehlende apk-Assets werden abgelehnt`() {
        val zwei = ReleaseFixtures.json(
            assets = listOf(ReleaseFixtures.asset(), ReleaseFixtures.asset(name = "alt.apk")),
        )
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, zwei).entry)
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, ReleaseFixtures.json(assets = emptyList())).entry)
        val nurSummen = ReleaseFixtures.json(assets = listOf(ReleaseFixtures.asset(name = "SHA256SUMS")))
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, nurSummen).entry)
    }

    @Test
    fun `unplausible Groesse und falscher Digest werden abgelehnt`() {
        val zuKlein = ReleaseFixtures.json(assets = listOf(ReleaseFixtures.asset(size = 0)))
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, zuKlein).entry)
        val falscherDigest = ReleaseFixtures.json(assets = listOf(ReleaseFixtures.asset(digest = "sha256:1234")))
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, falscherDigest).entry)
        val gueltig = GitHubReleases.parse(galerie, appStoreSigner, ReleaseFixtures.json())
        assertNotNull(gueltig.entry)
        assertFalse(gueltig.entry!!.sha256.isEmpty())
    }

    @Test
    fun `mehrere passende Assets werden abgelehnt`() {
        val release = ReleaseFixtures.json(
            assets = listOf(
                ReleaseFixtures.asset(name = "galerie-0.1.apk"),
                ReleaseFixtures.asset(name = "galerie-0.1-debug.apk"),
            ),
        )
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, release).entry)
    }

    @Test
    fun `externes APK-Asset wird abgelehnt`() {
        val release = ReleaseFixtures.json(
            assets = listOf(ReleaseFixtures.asset(name = "galerie-0.1.apk", external = true)),
        )
        assertNull(GitHubReleases.parse(galerie, appStoreSigner, release).entry)
    }

    @Test
    fun `ohne erwarteten Signierer wird abgelehnt`() {
        val lookup = GitHubReleases.parse(galerie, null, ReleaseFixtures.json())
        assertNull(lookup.entry)
        assertTrue(lookup.reason.contains("Signierer"))
    }
}
