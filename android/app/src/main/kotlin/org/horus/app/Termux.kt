package org.horus.app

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
        context.startActivity(launch)
        return null
    }
    val safeCmd = initialCommand.replace("\r", " ").trim()
    return launchTermuxScript(
        context = context,
        script = "cd \"$TERMUX_HOME/$cleanRepo\" 2>/dev/null || cd \"$TERMUX_HOME\"; $safeCmd; exec bash -l",
        background = false,
    )
}

private fun launchTermuxScript(context: Context, script: String, background: Boolean): String? {
    val intent = Intent("com.termux.RUN_COMMAND")
        .setComponent(ComponentName("com.termux", "com.termux.app.RunCommandService"))
        .putExtra("com.termux.RUN_COMMAND_PATH", TERMUX_BASH)
        .putExtra("com.termux.RUN_COMMAND_ARGUMENTS", arrayOf("-lc", script))
        .putExtra("com.termux.RUN_COMMAND_BACKGROUND", background)
    return try {
        if (context.startService(intent) == null) "Termux is not installed." else null
    } catch (_: SecurityException) {
        "Grant HORUS the 'Run commands in Termux environment' permission in Android Settings -> Apps -> HORUS -> Permissions."
    } catch (_: IllegalStateException) {
        "Open Termux once so its background service is active, then try again."
    }
}
