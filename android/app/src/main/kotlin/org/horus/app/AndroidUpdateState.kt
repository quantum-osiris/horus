package org.horus.app

import kotlinx.serialization.Serializable

internal enum class UpdateStage(val label: String, val step: Int = 0) {
    IDLE("Update the Termux CLI and Android app together from main."),
    STARTING("Starting horus android update in Termux…"),
    PACKAGES("Checking build tools…", 1),
    FETCH("Fetching main from GitHub…", 2),
    SOURCE("Checking the Android SDK…", 3),
    SDK("Installing SDK tools. Open Termux for license prompts.", 3),
    GRADLE("Building the Android app…", 4),
    DOWNLOAD("Downloading the signed APK from GitHub…", 4),
    VERIFY("Verifying the APK signature…", 5),
    CLI("Updating and checking the Termux CLI…", 6),
    INSTALL("Opening the Android installer…", 7),
    READY("Build complete. Confirm Install or Update in Android."),
    FAILED("Update stopped"),
}

@Serializable
internal data class AndroidUpdateState(
    val id: String = "",
    val startedAt: Long = 0,
    val stage: UpdateStage = UpdateStage.IDLE,
    val revision: String = "",
    val cliRevision: String = "",
    val tasks: Int = 0,
    val task: String = "",
    val digest: String = "",
    val releaseDigest: String = "",
    val syncOnly: Boolean = false,
    val error: String = "",
) {
    val running get() = stage in UpdateStage.STARTING..UpdateStage.INSTALL
    val label get() = if (releaseDigest.isEmpty()) stage.label else when (stage) {
        UpdateStage.STARTING -> "Starting the GitHub update in Termux…"
        UpdateStage.PACKAGES -> "Checking Termux packages…"
        UpdateStage.FETCH -> "Fetching CLI source for the signed APK…"
        UpdateStage.SOURCE -> "Checking the release commit…"
        UpdateStage.VERIFY -> "Checking the APK against the signed checksum…"
        UpdateStage.READY -> if (syncOnly) "CLI verified. The app already matches this release."
            else "CLI verified. Confirm Update in Android to finish."
        else -> stage.label
    }
    val progressAction get() = "org.horus.app.BUILD.$id"
    val resultAction get() = "org.horus.app.RESULT.$id"
    val timeoutMs get() = if (stage == UpdateStage.STARTING) 180_000L else 7_200_000L

    // The progress channel accepts only display data. It can never report final success.
    fun progress(action: String?, event: String): AndroidUpdateState {
        if (!running || action != progressAction || event.length > 180) return this
        val next = when (event) {
            "packages" -> copy(stage = UpdateStage.PACKAGES)
            "fetch" -> copy(stage = UpdateStage.FETCH)
            "download" -> copy(stage = UpdateStage.DOWNLOAD)
            "sdk" -> copy(stage = UpdateStage.SDK)
            "gradle" -> copy(stage = UpdateStage.GRADLE)
            "verify" -> copy(stage = UpdateStage.VERIFY)
            "cli" -> copy(stage = UpdateStage.CLI)
            else -> when {
                event.matches(Regex("source:[a-f0-9]{40}")) && (releaseDigest.isEmpty() || event == "source:$revision") ->
                    copy(stage = UpdateStage.SOURCE, revision = event.substringAfter(':'))
                revision.isNotEmpty() && event == "cli-ready:$revision" ->
                    copy(stage = UpdateStage.CLI, cliRevision = revision)
                event.matches(Regex("install:[a-f0-9]{64}")) && !syncOnly &&
                    (releaseDigest.isEmpty() || event == "install:$releaseDigest") ->
                    copy(stage = UpdateStage.INSTALL, digest = event.substringAfter(':'))
                else -> {
                    val match = Regex("task:([1-9][0-9]{0,5})(:[a-zA-Z0-9_:-]+)").matchEntire(event) ?: return this
                    val count = match.groupValues[1].toInt()
                    if (count <= tasks) return this
                    copy(stage = UpdateStage.GRADLE, tasks = count, task = match.groupValues[2])
                }
            }
        }
        return if (next.stage < stage) this else next
    }

    fun failure(message: String) = copy(stage = UpdateStage.FAILED, error = message, digest = "", cliRevision = "")

    fun result(action: String?, err: Int?, exitCode: Int?): AndroidUpdateState {
        if (!running || action != resultAction) return this
        // Termux reports Activity.RESULT_OK (-1) for its own success, plus the shell exit code.
        return when {
            err != -1 || exitCode == null ->
                failure("Termux could not run the update. Check allow-external-apps=true in ~/.termux/termux.properties and reload Termux.")
            exitCode == 0 && releaseDigest.isNotEmpty() -> copy(
                stage = UpdateStage.READY, cliRevision = revision, digest = if (syncOnly) "" else releaseDigest,
            )
            exitCode == 0 -> copy(stage = UpdateStage.READY)
            exitCode == 70 ->
                failure("Termux CLI update failed. Android installation stopped. Open Termux for details.")
            exitCode == 71 && (stage == UpdateStage.INSTALL || releaseDigest.isNotEmpty()) ->
                copy(stage = UpdateStage.FAILED, error = "Android’s installer did not open. Tap Reopen installer to try again.",
                    cliRevision = revision, digest = releaseDigest.ifEmpty { digest })
            exitCode == 72 -> failure("Release verification failed. Nothing installed. Check GitHub again.")
            exitCode == 73 -> failure("APK download failed. Check your connection and retry.")
            stage == UpdateStage.STARTING && (exitCode == 127 || exitCode == 2) ->
                failure("Install or update the HORUS CLI in Termux, then run horus android update once.")
            else -> failure("Update stopped (exit $exitCode). Open Termux for the build log.")
        }
    }
}
