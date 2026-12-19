plugins {
    id("com.android.application")
}

android {
    namespace = "app.lector"
    compileSdk = 36

    defaultConfig {
        applicationId = "app.lector"
        minSdk = 30
        targetSdk = 36
        versionCode = 1
        versionName = "1.0"
    }

    // The phone shows the same screens as the PC app: Lector/static, packed into the app as it is.
    sourceSets["main"].assets.srcDirs("../../static")

    androidResources {
        noCompress += listOf("sqlite", "woff2")
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
