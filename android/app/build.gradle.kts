plugins {
    id("com.android.application")
}

android {
    namespace = "app.mlbot"
    compileSdk = 35

    defaultConfig {
        applicationId = "app.mlbot"
        minSdk = 30
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
    }
}

// Hero, item and lane icons for the match history: the project's own assets, copied at build time.
abstract class CopyIcons : DefaultTask() {
    @get:InputDirectory abstract val heroes: DirectoryProperty
    @get:InputDirectory abstract val items: DirectoryProperty
    @get:InputDirectory abstract val lanes: DirectoryProperty
    @get:OutputDirectory abstract val output: DirectoryProperty
    @get:Inject abstract val files: FileSystemOperations

    @TaskAction
    fun copy() {
        files.sync {
            from(heroes) { into("heroes") }
            from(items) { into("items") }
            from(lanes) { into("lanes") }
            into(output)
        }
    }
}

val icons = tasks.register<CopyIcons>("icons") {
    val assets = rootProject.layout.projectDirectory.dir("../assets")
    heroes.set(assets.dir("heroes_icons"))
    items.set(assets.dir("item_icons"))
    lanes.set(assets.dir("lane_glyphs"))
}
androidComponents.onVariants { it.sources.assets?.addGeneratedSourceDirectory(icons, CopyIcons::output) }
