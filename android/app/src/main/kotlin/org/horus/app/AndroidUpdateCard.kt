package org.horus.app

import android.content.Intent
import android.content.pm.PackageManager
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.sp
import androidx.core.net.toUri

@Composable
internal fun AndroidUpdateCard() {
    val context = LocalContext.current
    LaunchedEffect(Unit) { AndroidUpdates.restore(context) }
    val state = AndroidUpdates.state
    var message by remember { mutableStateOf<String?>(null) }
    var denied by remember { mutableStateOf(false) }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        denied = !granted
        if (granted) AndroidUpdates.start(context)
    }
    val failed = state.stage == UpdateStage.FAILED
    val ready = state.stage == UpdateStage.READY
    val color = when {
        failed -> HorusPalette.ErrorRose
        ready -> HorusPalette.VerifiedGreen
        else -> HorusPalette.AccentCyan
    }
    SectionCard(
        title = "App updates",
        badge = if (state.revision.isEmpty()) "main" else "main · ${state.revision.take(7)}",
        badgeColor = color,
    ) {
        val step = state.stage.step
        val steps = UpdateStage.INSTALL.step
        val label = if (step > 0) "Step $step of $steps · ${state.stage.label}" else state.stage.label
        Text(state.error.ifEmpty { label }, color = if (failed) color else HorusPalette.TextPrimary)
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
        if (denied) {
            Text("Allow HORUS to run commands in Termux under Permissions.", color = HorusPalette.WarningAmber)
            TextButton(onClick = {
                context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, "package:${context.packageName}".toUri()))
            }) { Text("Open app settings") }
        }
        message?.let { Text(it, color = HorusPalette.WarningAmber) }
        if (ready && state.digest.isNotEmpty()) {
            OutlinedButton(onClick = { message = reopenInstaller(context, state.digest) }, modifier = Modifier.fillMaxWidth()) {
                Text("Reopen installer")
            }
        }
        if (!state.running) {
            Button(
                onClick = {
                    denied = false
                    message = null
                    when {
                        context.packageManager.getLaunchIntentForPackage("com.termux") == null ->
                            message = "Install Termux and open it once before updating HORUS."
                        context.checkSelfPermission(TERMUX_PERMISSION) != PackageManager.PERMISSION_GRANTED ->
                            permission.launch(TERMUX_PERMISSION)
                        else -> AndroidUpdates.start(context)
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text(if (failed) "Retry update" else "Update HORUS") }
        }
        if (state.running || failed || (ready && state.digest.isEmpty())) {
            OutlinedButton(
                onClick = { message = openTermuxInteractive(context) },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Open Termux") }
        }
    }
}
