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
    val error: String = "",
) {
    val running get() = stage in UpdateStage.STARTING..UpdateStage.INSTALL
    val progressAction get() = "org.horus.app.BUILD.$id"
    val resultAction get() = "org.horus.app.RESULT.$id"
    val timeoutMs get() = if (stage == UpdateStage.STARTING) 180_000L else 7_200_000L

    // The progress channel accepts only display data. It can never report final success.
    fun progress(action: String?, event: String): AndroidUpdateState {
        if (!running || action != progressAction || event.length > 180) return this
        val next = when (event) {
            "packages" -> copy(stage = UpdateStage.PACKAGES)
            "fetch" -> copy(stage = UpdateStage.FETCH)
            "sdk" -> copy(stage = UpdateStage.SDK)
            "gradle" -> copy(stage = UpdateStage.GRADLE)
            "verify" -> copy(stage = UpdateStage.VERIFY)
            "cli" -> copy(stage = UpdateStage.CLI)
            else -> when {
                event.matches(Regex("source:[a-f0-9]{40}")) ->
                    copy(stage = UpdateStage.SOURCE, revision = event.substringAfter(':'))
                revision.isNotEmpty() && event == "cli-ready:$revision" ->
                    copy(stage = UpdateStage.CLI, cliRevision = revision)
                event.matches(Regex("install:[a-f0-9]{64}")) ->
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
            exitCode == 0 -> copy(stage = UpdateStage.READY)
            exitCode == 70 ->
                failure("Termux CLI update failed. Android installation stopped. Open Termux for details.")
            exitCode == 71 && stage == UpdateStage.INSTALL ->
                copy(stage = UpdateStage.FAILED, error = "Android’s installer did not open. Tap Reopen installer to try again.")
            stage == UpdateStage.STARTING && (exitCode == 127 || exitCode == 2) ->
                failure("Install or update the HORUS CLI in Termux, then run horus android update once.")
            else -> failure("Update stopped (exit $exitCode). Open Termux for the build log.")
        }
    }
}
