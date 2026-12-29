package org.horus.app

import android.app.PendingIntent
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Context
import android.content.Intent

private const val TERMUX_HOME = "/data/data/com.termux/files/home"
private const val TERMUX_BASH = "/data/data/com.termux/files/usr/bin/bash"

/**
 * Ask Termux to start `horus serve` in a visible Termux session.
 * Requires `allow-external-apps=true` in `~/.termux/termux.properties` and `RUN_COMMAND` permission.
 */
fun startServerInTermux(context: Context, repo: String): String? {
    if (!repo.matches(Regex("[A-Za-z0-9_][A-Za-z0-9_./-]*")) || ".." in repo) {
        return "Use a plain project folder name under Termux home."
    }
    return launchTermuxScript(
        context = context,
        script = "if [ -f \"$TERMUX_HOME/.venvs/horus-alpha/bin/activate\" ]; then source \"$TERMUX_HOME/.venvs/horus-alpha/bin/activate\"; fi && exec horus serve --repo \"$TERMUX_HOME/$repo\"",
        background = false,
    )
}

/** Opens the Termux application directly, or dispatches a visible interactive command session. */
fun openTermuxInteractive(context: Context, workdirRepo: String = "horus", initialCommand: String = ""): String? {
    val cleanRepo = workdirRepo.takeIf { it.matches(Regex("[A-Za-z0-9_][A-Za-z0-9_./-]*")) && ".." !in it } ?: "horus"
    if (initialCommand.isBlank()) {
        val launch = context.packageManager.getLaunchIntentForPackage("com.termux")
            ?: return "Termux is not installed on this device."
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return try {
            context.startActivity(launch)
            null
        } catch (_: ActivityNotFoundException) {
            "Termux is not installed on this device."
        } catch (_: SecurityException) {
            "Open Termux manually and try again."
        }
    }
    val safeCmd = initialCommand.replace("\r", " ").trim()
    return launchTermuxScript(
        context = context,
        script = "cd \"$TERMUX_HOME/$cleanRepo\" 2>/dev/null || cd \"$TERMUX_HOME\"; $safeCmd; exec bash -l",
        background = false,
    )
}

internal fun launchTermuxUpdate(
    context: Context,
    id: String,
    result: PendingIntent,
    release: GitHubRelease?,
    syncOnly: Boolean,
): String? {
    require(id.matches(Regex("[a-f0-9]{32}")))
    if (githubBuild) {
        if (release == null) return "No verified GitHub release. Check again."
        val mode = if (syncOnly) "sync" else "upgrade"
        val script = try {
            context.assets.open("update-release.sh").bufferedReader().use { it.readText() }
        } catch (_: java.io.IOException) {
            return "Missing release updater. Reinstall the GitHub APK."
        }
        val channel = if (labPreviewBuild) " ${release.code}" else ""
        val args = "set -- $id ${release.revision} ${release.digest} $mode$channel\n"
        return launchTermuxScript(context, args + script, background = false, result = result)
    }
    val script = """
        export PATH="$TERMUX_HOME/.local/bin:${'$'}PATH"
        if [ -x "$TERMUX_HOME/.venvs/horus-alpha/bin/horus" ]; then
            source "$TERMUX_HOME/.venvs/horus-alpha/bin/activate"
        fi
        export HORUS_ANDROID_UPDATE_ID=$id
        exec horus android update
    """.trimIndent()
    return launchTermuxScript(context, script, background = false, result = result)
}

/** Android may suppress Termux's first attempt to open an activity from the background. */
internal fun reopenInstaller(context: Context, digest: String): String? {
    require(digest.matches(Regex("[a-f0-9]{64}")))
    openTermuxInteractive(context)?.let { return it }
    val root = "$TERMUX_HOME/.local/share/horus-build"
    val apk = if (githubBuild) "$root/HORUS.apk" else "$root/main/android/app/build/outputs/apk/debug/app-debug.apk"
    return launchTermuxScript(
        context,
        "echo '$digest  $apk' | sha256sum -c - && termux-open --view --content-type application/vnd.android.package-archive '$apk'",
        background = false,
    )
}

internal enum class GatewayAction(val verb: String) { LOGIN("login"), BUDGET("budget"), LOGOUT("logout") }

// Keep credentials and prompts out of shell arguments. Use the same Python environment as the updater.
private val gatewayShell = """
    export PATH="$TERMUX_HOME/.local/bin:${'$'}PATH"
    if [ -x "$TERMUX_HOME/.venvs/horus-alpha/bin/horus" ]; then
        source "$TERMUX_HOME/.venvs/horus-alpha/bin/activate" || exit 1
    fi
""".trimIndent()

internal fun startGatewaySetup(context: Context, action: GatewayAction) =
    launchTermuxScript(context, "$gatewayShell\nhorus gateway ${action.verb}\nexec bash -l", background = false)

internal fun startGatewayRequest(context: Context, input: String, callback: PendingIntent) =
    launchTermuxScript(context, "$gatewayShell\nexec horus gateway bridge", true, callback, input)

private fun launchTermuxScript(
    context: Context,
    script: String,
    background: Boolean,
    result: PendingIntent? = null,
    input: String? = null,
): String? {
    val intent = Intent("com.termux.RUN_COMMAND")
        .setComponent(ComponentName("com.termux", "com.termux.app.RunCommandService"))
        .putExtra("com.termux.RUN_COMMAND_PATH", TERMUX_BASH)
        .putExtra("com.termux.RUN_COMMAND_ARGUMENTS", arrayOf("-lc", script))
        .putExtra("com.termux.RUN_COMMAND_BACKGROUND", background)
    if (input != null) intent.putExtra("com.termux.RUN_COMMAND_STDIN", input + "\n")
    if (result != null) {
        // Interactive terminal for SDK prompts, without initially switching away from HORUS.
        intent.putExtra("com.termux.RUN_COMMAND_SESSION_ACTION", "2")
            .putExtra("com.termux.RUN_COMMAND_WORKDIR", TERMUX_HOME)
            .putExtra("com.termux.RUN_COMMAND_COMMAND_LABEL", if (input != null) "HORUS · Neon" else "Update HORUS")
            .putExtra("com.termux.RUN_COMMAND_PENDING_INTENT", result)
    }
    return try {
        if (context.startService(intent) == null) "Termux is not installed." else null
    } catch (_: SecurityException) {
        "Grant HORUS the 'Run commands in Termux environment' permission in Android Settings -> Apps -> HORUS -> Permissions."
    } catch (_: IllegalStateException) {
        "Open Termux once so its background service is active, then try again."
    }
}
