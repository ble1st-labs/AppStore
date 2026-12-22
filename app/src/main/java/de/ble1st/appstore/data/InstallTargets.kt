package de.ble1st.appstore.data

/** Woher der erwartete Signierer eines Installationsziels kommt. */
enum class SignerSource {
    /** Signatur des App Stores selbst – die Suite teilt einen Schlüssel. */
    APPSTORE,

    /** Fester Fingerabdruck aus dem Ziel-Repo; derzeit nur Vigil mit eigenem Release-Schlüssel. */
    PINNED,
}

/** Eine App, die dieser Store installiert und aktualisiert. */
data class InstallTarget(
    val id: String,
    val displayName: String,
    val packageName: String,
    val repository: String,
    val signerSource: SignerSource,
    val pinnedSignerSha256: String? = null,
)

/** Warum ein Katalogeintrag nicht installiert werden darf. */
enum class SignerRejection {
    NOT_A_TARGET,
    APPSTORE_SIGNER_UNKNOWN,
    MALFORMED_SIGNER,
    FOREIGN_SIGNER,
}

/**
 * Die Installationsziele des Stores: die Apps der Suite plus Vigil. Dieselbe Liste steht für den
 * Katalog-Bau in `tools/installziele.json` (Test `InstallTargetPolicyTest` gleicht die
 * Vigil-Signatur mit der dort hinterlegten ab).
 *
 * Alle Suite-Apps tragen dieselbe Signatur wie der App Store (`tools/suite-release-secrets.sh` legt
 * dafür einen Keystore in alle Repos). Vigil ist die einzige Ausnahme und bleibt auf dem in seinem
 * Repo geführten Release-Zertifikat (`tools/release-fingerprint.txt`) festgenagelt.
 */
object InstallTargets {
    /** SHA-256 des Vigil-Release-Zertifikats, ohne Doppelpunkte und klein geschrieben. */
    const val VIGIL_SIGNER_SHA256 = "ae8b8aa873bfa08a9b0f4f72a7b61b57c37e4a537779f3d164a629dc998e70d7"

    val all: List<InstallTarget> = listOf(
        InstallTarget("betrachter", "Betrachter", "de.ble1st.betrachter", "ble1st-labs/Betrachter", SignerSource.APPSTORE),
        InstallTarget("dateimanager", "Dateimanager", "de.ble1st.dateimanager", "ble1st-labs/Dateimanager", SignerSource.APPSTORE),
        InstallTarget("galerie", "Galerie", "de.ble1st.galerie", "ble1st-labs/Galerie", SignerSource.APPSTORE),
        InstallTarget("kalender", "Kalender", "de.ble1st.kalender", "ble1st-labs/Kalender", SignerSource.APPSTORE),
        InstallTarget("nachrichten", "Nachrichten", "de.ble1st.nachrichten", "ble1st-labs/Nachrichten", SignerSource.APPSTORE),
        InstallTarget("netzwerkzeug", "Netzwerkzeug", "de.ble1st.netzwerkzeug", "ble1st-labs/Netzwerkzeug", SignerSource.APPSTORE),
        InstallTarget("silberling", "Silberling", "de.ble1st.silberling", "ble1st-labs/Silberling", SignerSource.APPSTORE),
        InstallTarget("telefon", "Telefon", "de.ble1st.telefon", "ble1st-labs/Telefon", SignerSource.APPSTORE),
        InstallTarget("vigil", "Vigil", "de.ble1st.vigil", "ble1st-labs/vigil", SignerSource.PINNED, VIGIL_SIGNER_SHA256),
    )

    private val byPackage: Map<String, InstallTarget> = all.associateBy { it.packageName }

    fun forPackage(packageName: String): InstallTarget? = byPackage[packageName]
}

/**
 * Reine Prüflogik ohne Android-Abhängigkeit (JVM-Unit-Tests): welcher Signierer für einen
 * Katalogeintrag erwartet wird und ob er dazu passt.
 *
 * [appStoreSignerSha256] ist der zur Laufzeit ermittelte Fingerabdruck des App-Store-Zertifikats
 * ([AppSigner]). Damit gilt ohne fest eingetragene Konstante: Suite-Apps sind genau dann
 * installierbar, wenn sie mit demselben Schlüssel signiert sind wie dieser Store. `null` (nicht
 * ermittelbar) lehnt ab statt zu überspringen – fail-closed wie in [ApkVerification].
 */
object InstallTargetPolicy {
    /** Akzeptiert Hex mit oder ohne Doppelpunkte, jede Schreibweise; sonst `null`. */
    fun normalizeSha256(value: String?): String? {
        val cleaned = value?.trim()?.replace(":", "")?.lowercase().orEmpty()
        return cleaned.takeIf { ApkVerification.isSha256Hex(it) }
    }

    fun expectedSigner(target: InstallTarget, appStoreSignerSha256: String?): String? = when (target.signerSource) {
        SignerSource.APPSTORE -> normalizeSha256(appStoreSignerSha256)
        SignerSource.PINNED -> normalizeSha256(target.pinnedSignerSha256)
    }

    /** `null` heißt: Eintrag darf installiert werden. */
    fun rejectionFor(entry: CatalogEntry, appStoreSignerSha256: String?): SignerRejection? {
        val target = InstallTargets.forPackage(entry.packageName) ?: return SignerRejection.NOT_A_TARGET
        val expected = expectedSigner(target, appStoreSignerSha256) ?: return SignerRejection.APPSTORE_SIGNER_UNKNOWN
        val actual = normalizeSha256(entry.signerSha256) ?: return SignerRejection.MALFORMED_SIGNER
        return if (actual == expected) null else SignerRejection.FOREIGN_SIGNER
    }

    /** Wirft [SecurityException] mit Begründung – Aufruf direkt vor dem Öffnen der Install-Session. */
    fun requireAllowed(entry: CatalogEntry, appStoreSignerSha256: String?) {
        when (rejectionFor(entry, appStoreSignerSha256)) {
            null -> return
            SignerRejection.NOT_A_TARGET ->
                throw SecurityException("${entry.packageName} ist kein Installationsziel dieses Stores")
            SignerRejection.APPSTORE_SIGNER_UNKNOWN ->
                throw SecurityException("Signatur des App Stores nicht ermittelbar – Installation von ${entry.packageName} abgelehnt")
            SignerRejection.MALFORMED_SIGNER ->
                throw SecurityException("Katalogeintrag ${entry.packageName} nennt keinen gültigen Signierer")
            SignerRejection.FOREIGN_SIGNER ->
                throw SecurityException("${entry.packageName} ist nicht mit dem erwarteten Schlüssel signiert")
        }
    }
}
