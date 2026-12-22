import java.util.Base64
import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

// Release-Signing wird NICHT im Repo abgelegt. Die Werte kommen wahlweise aus
// Umgebungsvariablen oder aus einer lokalen, nicht versionierten keystore.properties-Datei
// neben diesem build.gradle.kts. Fehlen sie, bricht jeder Release-Build ab (siehe
// verifyReleaseSigning unten) – früher fiel er still auf die Debug-Signatur zurück. Ein so
// signiertes Release wäre entweder nicht als Update installierbar oder machte den öffentlich
// bekannten Debug-Schlüssel zur Identität der App; gerade für einen App-Store inakzeptabel.
val keystorePropertiesFile = rootProject.file("app/keystore.properties")
val keystoreProperties = Properties().apply {
    if (keystorePropertiesFile.exists()) {
        keystorePropertiesFile.inputStream().use { load(it) }
    }
}

fun releaseSigningValue(key: String): String? =
    System.getenv(key)?.takeIf { it.isNotBlank() }
        ?: keystoreProperties.getProperty(key)?.takeIf { it.isNotBlank() }

val releaseStorePath = releaseSigningValue("APPSTORE_KEYSTORE_PATH")
val releaseStorePassword = releaseSigningValue("APPSTORE_KEYSTORE_PASSWORD")
val releaseKeyAlias = releaseSigningValue("APPSTORE_KEY_ALIAS")
val releaseKeyPassword = releaseSigningValue("APPSTORE_KEY_PASSWORD")
val hasReleaseSigningSecrets = listOf(
    releaseStorePath,
    releaseStorePassword,
    releaseKeyAlias,
    releaseKeyPassword
).all { !it.isNullOrBlank() }

// Öffentlicher Ed25519-Schlüssel, mit dem der Server-Katalog signiert ist (siehe
// CatalogRepository / tools/README.md). Nicht geheim, aber bewusst nicht fest im Quelltext: Er kommt
// aus der Umgebungsvariable, einer Gradle-Property oder app/keystore.properties
// (APPSTORE_CATALOG_PUBKEY, 32 Byte als Hex oder Base64). Fehlt er, baut Debug trotzdem – der Katalog
// bleibt dann fail-closed leer; Release bricht ab (verifyReleaseSigning).
fun catalogValue(key: String): String? =
    System.getenv(key)?.takeIf { it.isNotBlank() }
        ?: providers.gradleProperty(key).orNull?.takeIf { it.isNotBlank() }
        ?: keystoreProperties.getProperty(key)?.takeIf { it.isNotBlank() }

val catalogPublicKey: String = catalogValue("APPSTORE_CATALOG_PUBKEY").orEmpty().trim()

// Ein gesetzter, aber kaputter Schlüssel ist immer ein Konfigurationsfehler – lieber sofort
// scheitern als eine App bauen, die jeden Katalog ablehnt.
if (catalogPublicKey.isNotEmpty()) {
    val decoded: ByteArray? = if (Regex("^[0-9a-fA-F]{64}$").matches(catalogPublicKey)) {
        catalogPublicKey.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
    } else {
        runCatching { Base64.getDecoder().decode(catalogPublicKey) }.getOrNull()
    }
    if (decoded == null || decoded.size != 32) {
        throw GradleException("APPSTORE_CATALOG_PUBKEY ist kein 32-Byte-Ed25519-Schlüssel (Hex oder Base64).")
    }
}

// Eingebauter Mindest-Zeitstempel (Unix-Sekunden): auch eine frische Installation akzeptiert keinen
// Katalog, der älter ist. Standard = 2026-09-24 00:00 UTC, per APPSTORE_CATALOG_MIN_TIMESTAMP anhebbar.
val catalogMinTimestamp: Long = catalogValue("APPSTORE_CATALOG_MIN_TIMESTAMP")?.trim()?.toLongOrNull()
    ?: 1_790_208_000L

android {
    namespace = "de.ble1st.appstore"
    compileSdk {
        version = release(37)
    }

    defaultConfig {
        applicationId = "de.ble1st.appstore"
        minSdk = 26
        targetSdk = 37
        // Release-Builds erhalten Version und versionCode aus dem Workflow (Schritt
        // "Naechste Version bestimmen" in .github/workflows/release.yml); lokale
        // Builds nutzen die Basiswerte.
        versionCode = System.getenv("RELEASE_VERSION_CODE")?.toIntOrNull() ?: 1
        versionName = System.getenv("RELEASE_VERSION_NAME") ?: "0.1"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"

        buildConfigField("String", "CATALOG_PUBKEY", "\"$catalogPublicKey\"")
        buildConfigField("long", "CATALOG_MIN_TIMESTAMP", "${catalogMinTimestamp}L")
    }

    if (hasReleaseSigningSecrets) {
        signingConfigs {
            create("release") {
                storeFile = file(releaseStorePath!!)
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
                enableV3Signing = true
            }
        }
    }

    buildTypes {
        release {
            optimization {
                enable = true
            }
            if (hasReleaseSigningSecrets) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

// Fehlende Signing-Secrets lassen den Release-Build hart scheitern statt ihn mit dem Debug-Key zu
// signieren. Als eigene Task statt taskGraph.whenReady, damit der Configuration Cache mitspielt:
// die Task hält nur den Boolean, keine Projekt-Referenzen.
val verifyReleaseSigning = tasks.register("verifyReleaseSigning") {
    val secretsPresent = hasReleaseSigningSecrets
    val catalogKeyPresent = catalogPublicKey.isNotEmpty()
    doLast {
        // Ein Release ohne Katalog-Schlüssel könnte nie einen Katalog anzeigen – das ist kein
        // brauchbarer Store, sondern ein vergessener Build-Parameter.
        if (!catalogKeyPresent) {
            throw GradleException(
                "APPSTORE_CATALOG_PUBKEY fehlt: Öffentlichen Ed25519-Schlüssel des Katalogs als " +
                    "Umgebungsvariable, Gradle-Property oder in app/keystore.properties setzen " +
                    "(siehe tools/README.md)."
            )
        }
        if (!secretsPresent) {
            throw GradleException(
                "Release-Signing fehlt: APPSTORE_KEYSTORE_PATH, APPSTORE_KEYSTORE_PASSWORD, " +
                    "APPSTORE_KEY_ALIAS und APPSTORE_KEY_PASSWORD als Umgebungsvariablen oder in " +
                    "app/keystore.properties setzen. Ein Release mit Debug-Signatur wird nicht gebaut."
            )
        }
    }
}
tasks.matching { it.name == "preReleaseBuild" }.configureEach { dependsOn(verifyReleaseSigning) }

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.material)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.ui)
    implementation(libs.androidx.ui.graphics)
    implementation(libs.androidx.ui.tooling.preview)
    implementation(libs.androidx.material3)
    implementation(libs.androidx.material.icons.extended)
    implementation(libs.androidx.navigation.compose)
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.kotlinx.coroutines.android)
    // Ed25519-Prüfung der Katalog-Signatur (reines Java, ab API 26 lauffähig) – keine Eigenimplementierung.
    implementation(libs.tink.android)

    debugImplementation(libs.androidx.ui.tooling)

    testImplementation(libs.junit)
    // Android stellt org.json zur Laufzeit bereit, in JVM-Unit-Tests sind es nur Stubs.
    testImplementation(libs.org.json)
    androidTestImplementation(platform(libs.androidx.compose.bom))
    androidTestImplementation(libs.androidx.junit)
    androidTestImplementation(libs.androidx.espresso.core)
}

// Lizenzen: LICENSE und THIRD-PARTY-NOTICES.md aus dem Repo-Wurzelverzeichnis als
// App-Assets bereitstellen (eine einzige Quelle im Repo); der Lizenzbildschirm
// unter Einstellungen zeigt sie an.
val lizenzVerzeichnis = layout.buildDirectory.dir("generated/lizenzen")
val kopiereLizenzen = tasks.register<Copy>("kopiereLizenzen") {
    from(rootProject.rootDir) {
        include("LICENSE", "THIRD-PARTY-NOTICES.md")
    }
    into(lizenzVerzeichnis)
}

android {
    sourceSets.getByName("main") {
        assets.srcDir(lizenzVerzeichnis.get())
    }
}

tasks.named("preBuild") {
    dependsOn(kopiereLizenzen)
}
