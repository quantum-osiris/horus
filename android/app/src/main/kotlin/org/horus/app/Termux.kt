package org.horus.app

import android.content.ComponentName
import android.content.Context
import android.content.Intent

private const val HOME = "/data/data/com.termux/files/home"

/**
 * Ask Termux to run `horus serve` in a visible Termux session.
 * Needs `allow-external-apps=true` in ~/.termux/termux.properties and the RUN_COMMAND permission.
 */
fun startServerInTermux(context: Context, repo: String): String? {
    // The folder name is typed by the user and ends up in a shell command, so allow plain names only.
    if (!repo.matches(Regex("[A-Za-z0-9_][A-Za-z0-9_./-]*")) || ".." in repo) return "Use a folder name under your Termux home."
    val intent = Intent("com.termux.RUN_COMMAND")
        .setComponent(ComponentName("com.termux", "com.termux.app.RunCommandService"))
        .putExtra("com.termux.RUN_COMMAND_PATH", "/data/data/com.termux/files/usr/bin/bash")
        .putExtra(
            "com.termux.RUN_COMMAND_ARGUMENTS",
            arrayOf("-c", "source $HOME/.venvs/horus-alpha/bin/activate && exec horus serve --repo \"$HOME/$repo\""),
        )
        .putExtra("com.termux.RUN_COMMAND_BACKGROUND", false)
    return try {
        if (context.startService(intent) == null) "Termux is not installed." else null
    } catch (e: SecurityException) {
        "Allow HORUS to run commands in Termux (app permissions)."
    } catch (e: IllegalStateException) {
        "Open Termux once, then try again."
    }
}
