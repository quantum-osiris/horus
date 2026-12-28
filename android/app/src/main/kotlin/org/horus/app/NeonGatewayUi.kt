package org.horus.app

import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

@Composable
internal fun NeonSetupCard() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var setup by remember { mutableStateOf<GatewayAction?>(null) }
    var message by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    fun open(action: GatewayAction) {
        message = startGatewaySetup(context, action) ?: "Finish in Termux, then check usage here."
    }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) setup?.let(::open) else message = "Allow HORUS to run commands in Termux."
        setup = null
    }
    fun start(action: GatewayAction) {
        when {
            context.packageManager.getLaunchIntentForPackage("com.termux") == null -> message = "Install and open Termux first."
            context.checkSelfPermission(TERMUX_PERMISSION) == PackageManager.PERMISSION_GRANTED -> open(action)
            else -> {
                setup = action
                permission.launch(TERMUX_PERMISSION)
            }
        }
    }
    SectionCard(title = "Neon AI Gateway", badge = "OPT-IN", badgeColor = HorusPalette.AccentCyan) {
        Text("Ollama stays local. To use Neon, sync the CLI above and sign in to the development gateway in Termux.",
            color = HorusPalette.TextSecondary)
        Text("Open Chat → model picker → Load Neon models. Paid chat starts locked. The daily limit applies to both clients on this phone.",
            color = HorusPalette.TextSecondary)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { start(GatewayAction.LOGIN) }) { Text("Sign in") }
            OutlinedButton(onClick = { start(GatewayAction.BUDGET) }) { Text("Daily limit") }
        }
        Row {
            TextButton(enabled = !busy, onClick = {
                busy = true
                scope.launch {
                    try {
                        val reply = NeonGateway.request(context, """{"op":"status"}""")
                        message = (if (reply.connected) "Signed in" else "Signed out") + "\n" + reply.summary
                    } catch (e: ChatUnavailable) {
                        message = e.userMessage
                    } finally { busy = false }
                }
            }) { Text(if (busy) "Checking…" else "Check usage") }
            TextButton(onClick = { start(GatewayAction.LOGOUT) }) { Text("Sign out") }
        }
        if (message.isNotEmpty()) Text(message, color = HorusPalette.TextPrimary)
    }
}

@Composable
internal fun NeonChoices(selected: NeonModel?, onSetup: () -> Unit, choose: (NeonModel) -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var report by remember { mutableStateOf<GatewayReport?>(null) }
    var issue by remember { mutableStateOf("") }
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        HorizontalDivider()
        Text("Neon · development", style = MaterialTheme.typography.titleMedium)
        Text("Only your next message is sent to Neon on each turn. No history, files or tools. Avoid private information.",
            color = HorusPalette.TextSecondary, style = MaterialTheme.typography.bodySmall)
        Row {
            OutlinedButton(enabled = !busy, onClick = {
                busy = true
                report = null
                issue = ""
                scope.launch {
                    try {
                        report = NeonGateway.request(context, """{"op":"models"}""")
                    } catch (e: ChatUnavailable) {
                        issue = e.userMessage
                    } finally { busy = false }
                }
            }) { Text(if (report == null) "Load Neon models" else "Refresh prices") }
            TextButton(onClick = onSetup) { Text("Setup") }
        }
        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (issue.isNotEmpty()) Text(issue, color = HorusPalette.WarningAmber)
        report?.let { state ->
            Text(state.summary, style = MaterialTheme.typography.bodySmall)
            if (state.models.isEmpty()) Text("No eligible text models at verified prices.")
            if (state.cap == 0L) Text("Free only · set a daily limit to unlock paid chat.", color = HorusPalette.TextSecondary)
            state.models.forEach { model ->
                val locked = !model.free && state.cap <= state.used
                Column(Modifier.fillMaxWidth().clickable(enabled = !locked) { choose(model) }.padding(vertical = 10.dp)) {
                    Text(model.name, color = when {
                        locked -> HorusPalette.TextMuted
                        model.id == selected?.id -> HorusPalette.AccentCyan
                        else -> HorusPalette.TextPrimary
                    })
                    Text((if (locked) "Locked · " else "") + model.price, style = MaterialTheme.typography.bodySmall,
                        color = HorusPalette.TextSecondary)
                }
            }
        }
    }
}
