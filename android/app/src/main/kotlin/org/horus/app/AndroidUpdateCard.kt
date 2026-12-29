package org.horus.app

import android.content.Intent
import android.content.pm.PackageManager
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.net.toUri
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

internal data class AndroidUpdateLauncher(val denied: Boolean, val problem: String?, val start: () -> Unit)

// Keep the permission callback alive when a banner tap navigates to Setup.
@Composable
internal fun rememberAndroidUpdateLauncher(): AndroidUpdateLauncher {
    val context = LocalContext.current
    var message by remember { mutableStateOf<String?>(null) }
    var denied by remember { mutableStateOf(false) }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        denied = !granted
        if (granted) AndroidUpdates.start(context)
    }
    return AndroidUpdateLauncher(denied, message) {
        denied = false
        message = null
        when {
            context.packageManager.getLaunchIntentForPackage("com.termux") == null ->
                message = "Install Termux and open it once before updating HORUS."
            context.checkSelfPermission(TERMUX_PERMISSION) != PackageManager.PERMISSION_GRANTED ->
                permission.launch(TERMUX_PERMISSION)
            else -> AndroidUpdates.start(context)
        }
    }
}

@Composable
internal fun AndroidUpdateBanner(visible: Boolean, onDetails: () -> Unit, onUpdate: () -> Unit) {
    if (labPreviewBuild) return
    val revision = AndroidUpdates.main.state
    val running = AndroidUpdates.state.running
    var dismissed by remember(revision.latest, revision.release, running) { mutableStateOf(false) }
    if (!visible || dismissed || revision.checking) return
    LaunchedEffect(revision, running) {
        if (!running && !revision.available) {
            delay(8_000)
            dismissed = true
        }
    }
    Surface(color = HorusPalette.BgElevated) {
        Row(
            Modifier.fillMaxWidth().padding(start = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f)) {
                val title = when {
                    running -> "Update in progress"
                    revision.error != null -> "Update check unavailable"
                    revision.available -> "Update CLI and app"
                    else -> revision.status
                }
                Text(title, color = HorusPalette.AccentCyan, fontSize = 13.sp)
                Text("Installed ${revision.installedLabel}  ·  main ${revision.latestLabel}",
                    color = HorusPalette.TextSecondary, fontSize = 12.sp)
                revision.release?.let {
                    Text("GitHub APK  ${it.revision.take(10)}", color = HorusPalette.TextSecondary, fontSize = 12.sp)
                }
            }
            if (revision.available && !running) {
                Button(onClick = onUpdate) { Text("Update both") }
            } else {
                TextButton(onClick = onDetails) { Text(if (running) "Progress" else "Details") }
            }
            IconButton(onClick = { dismissed = true }) {
                Icon(Icons.Default.Close, contentDescription = "Dismiss update status", tint = HorusPalette.TextMuted)
            }
        }
    }
}

@Composable
internal fun AndroidUpdateCard(launcher: AndroidUpdateLauncher) {
    val context = LocalContext.current
    if (labPreviewBuild) {
        SectionCard(
            title = "App updates",
            subtitle = "Install the next HORUS Lab Preview APK from GitHub. Termux updates are separate.",
            badge = BuildConfig.VERSION_NAME,
        ) {
            var failed by remember { mutableStateOf(false) }
            val releases = "https://github.com/quantum-osiris/horus/releases?q=Lab+Preview"
            Button(onClick = {
                failed = runCatching {
                    context.startActivity(Intent(Intent.ACTION_VIEW, releases.toUri()))
                }.isFailure
            }) { Text("View Lab Preview releases") }
            if (failed) Text(releases, color = HorusPalette.WarningAmber)
        }
        return
    }
    val scope = rememberCoroutineScope()
    val state = AndroidUpdates.state
    val revision = AndroidUpdates.main.state
    var message by remember { mutableStateOf<String?>(null) }
    val failed = state.stage == UpdateStage.FAILED
    val ready = state.stage == UpdateStage.READY
    val color = when {
        failed -> HorusPalette.ErrorRose
        ready -> HorusPalette.VerifiedGreen
        else -> HorusPalette.AccentCyan
    }
    SectionCard(
        title = "App updates",
        badge = if (githubBuild) "GitHub" else if (state.revision.isEmpty()) "main" else "Build · ${state.revision.take(10)}",
        badgeColor = color,
    ) {
        Text("Android app  ${revision.installedLabel}\nLatest main  ${revision.latestLabel}",
            fontFamily = FontFamily.Monospace, color = HorusPalette.TextPrimary, fontSize = 14.sp)
        if (githubBuild) {
            Text("GitHub APK   " + (revision.release?.revision?.take(10) ?: "—"),
                fontFamily = FontFamily.Monospace, color = HorusPalette.TextPrimary, fontSize = 14.sp)
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(revision.status, modifier = Modifier.weight(1f), color = when {
                revision.current -> HorusPalette.VerifiedGreen
                revision.error != null -> HorusPalette.WarningAmber
                else -> HorusPalette.AccentCyan
            })
            TextButton(
                enabled = !revision.checking,
                onClick = { scope.launch { AndroidUpdates.main.check(manual = true) } },
            ) { Text("Check again") }
        }
        val step = state.stage.step
        val steps = UpdateStage.INSTALL.step
        val label = when {
            githubBuild && state.stage == UpdateStage.IDLE ->
                "Set up the CLI in Termux or update both from the signed release. No phone build required."
            step > 0 && !state.syncOnly -> "Step $step of $steps · ${state.label}"
            else -> state.label
        }
        Text(state.error.ifEmpty { label }, color = if (failed) color else HorusPalette.TextPrimary)
        if ((ready || failed) && state.cliRevision.isNotEmpty()) {
            Text("Termux CLI updated to ${state.cliRevision.take(10)}. Restart open HORUS sessions to use it.",
                color = HorusPalette.TextSecondary, fontSize = 13.sp)
        }
        if (state.stage == UpdateStage.STARTING) {
            LinearProgressIndicator(modifier = Modifier.fillMaxWidth(), color = color)
        } else if (state.running) {
            LinearProgressIndicator(
                progress = { step.toFloat() / steps },
                modifier = Modifier.fillMaxWidth(),
                color = color,
            )
            if (state.stage == UpdateStage.GRADLE && state.tasks > 0) {
                Text("Task ${state.tasks}  ${state.task}", fontFamily = FontFamily.Monospace,
                    color = HorusPalette.TextSecondary, fontSize = 12.sp)
            }
        }
        if (launcher.denied) {
            Text("Allow HORUS to run commands in Termux under Permissions.", color = HorusPalette.WarningAmber)
            TextButton(onClick = {
                context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, "package:${context.packageName}".toUri()))
            }) { Text("Open app settings") }
        }
        (launcher.problem ?: message)?.let { Text(it, color = HorusPalette.WarningAmber) }
        if ((ready || failed) && state.digest.isNotEmpty()) {
            OutlinedButton(onClick = { message = reopenInstaller(context, state.digest) }, modifier = Modifier.fillMaxWidth()) {
                Text("Reopen installer")
            }
        }
        if (!state.running) {
            Button(
                enabled = !githubBuild || revision.release != null,
                onClick = {
                    message = null
                    launcher.start()
                },
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text(when {
                    githubBuild && revision.current -> "Install or sync Termux CLI"
                    failed -> "Retry update"
                    revision.current -> "Reinstall CLI and app"
                    else -> "Update CLI and app"
                })
            }
        }
        if (state.running || failed || (ready && state.digest.isEmpty() && !state.syncOnly)) {
            OutlinedButton(
                onClick = { message = openTermuxInteractive(context) },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Open Termux") }
        }
    }
}
