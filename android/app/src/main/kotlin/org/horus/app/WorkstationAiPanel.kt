package org.horus.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.osiris.android.sdk.ExecutionAdapterType
import org.osiris.android.sdk.HorusRuntimeSdk
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.bool
import org.osiris.android.sdk.str
import java.io.IOException

internal data class WorkstationAiUndo(val filePath: String, val previousText: String)

/** State of the workstation's AI tools. One per workstation screen; survives posture changes. */
@Stable
internal class WorkstationAiController {
    /** Null means each tool uses its own default role (Explain asks THOTH, Find bugs asks EQD). */
    var roleOverride by mutableStateOf<WorkstationAiRole?>(null)
    var prompt by mutableStateOf("")
    var busyAction by mutableStateOf<WorkstationAiAction?>(null)
        private set
    var result by mutableStateOf<WorkstationAiResult?>(null)
    var error by mutableStateOf<String?>(null)
    var notice by mutableStateOf<String?>(null)
    /** The file's text before the last Replace or Insert below, so one tap can put it back. */
    var undo by mutableStateOf<WorkstationAiUndo?>(null)
    private var job: Job? = null

    fun start(
        scope: CoroutineScope,
        coordinator: HorusWorkstationCoordinator,
        action: WorkstationAiAction,
        filePath: String,
        language: String,
        buffer: String,
        selectionStart: Int,
        selectionEnd: Int,
    ) {
        val role = roleOverride ?: action.defaultRole
        val plan = WorkstationAiPlanner.plan(action, role, filePath, language, buffer, selectionStart, selectionEnd, prompt)
        when (plan) {
            is WorkstationAiPlan.Blocked -> {
                error = plan.reason
                notice = null
            }
            is WorkstationAiPlan.Ready -> {
                job?.cancel()
                error = null
                notice = null
                result = null
                busyAction = action
                job = scope.launch {
                    val outcome = try {
                        Result.success(askLocalModel(coordinator, plan.request))
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        Result.failure(e)
                    }
                    busyAction = null
                    outcome.onSuccess { (raw, route) ->
                        val cleaned = WorkstationAiResults.clean(action, raw)
                        if (cleaned.isBlank()) {
                            error = "${route.label} returned an empty answer."
                        } else {
                            result = WorkstationAiResult(
                                request = plan.request,
                                text = cleaned,
                                note = WorkstationAiResults.note(action, cleaned, plan.request.truncated),
                                route = route,
                            )
                        }
                    }.onFailure { e ->
                        error = e.message ?: "The local model did not answer."
                    }
                }
            }
        }
    }

    fun cancel() {
        job?.cancel()
        job = null
        busyAction = null
    }

    fun dismiss() {
        result = null
        error = null
    }
}

/**
 * Sends one request through the app's existing local routing: HORUS on the paired PC or in Termux,
 * or Ollama in Termux. There is no cloud route, and a HORUS placeholder answer is an error, not a result.
 */
internal suspend fun askLocalModel(
    coordinator: HorusWorkstationCoordinator,
    request: WorkstationAiRequest,
): Pair<String, WorkstationAiRoute> = withContext(Dispatchers.IO) {
    val modelTag = coordinator.prefs.primaryModel
    val (sdk, decision) = coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
    val route = WorkstationAiRoute.from(
        hasEndpoint = decision.endpoint != null,
        targetIsBeta = decision.target == ExecutionAdapterType.NODE_BETA_REMOTE,
        useDirectLocalOllama = decision.useDirectLocalOllama,
    )
    val maxTokens = if (request.action.output == WorkstationAiOutput.PROSE) 900 else 1800
    val text = when {
        sdk != null -> {
            val res = sdk.infer(
                prompt = request.userPrompt,
                systemPrompt = request.systemPrompt,
                model = modelTag,
                maxTokens = maxTokens,
            )
            if (res.bool("is_fixture")) {
                throw IOException("${route.label} has no local model loaded, so it sent a placeholder instead of an answer.")
            }
            res.str("text")
        }
        decision.useDirectLocalOllama -> HorusRuntimeSdk.localAlphaOllamaGenerate(
            prompt = request.userPrompt,
            systemPrompt = request.systemPrompt,
            model = modelTag,
        )
        else -> throw IOException("No local model reachable. ${decision.reason}")
    }
    text to route
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun WorkstationAiPanel(
    controller: WorkstationAiController,
    aiEnabled: Boolean,
    onToggleAi: () -> Unit,
    selectionSummary: String,
    reachabilityNote: String?,
    activeFilePath: String,
    currentText: String,
    existingPaths: Collection<String>,
    onRunAction: (WorkstationAiAction) -> Unit,
    onApplyEdit: (WorkstationBufferEdit) -> Unit,
    onOpenNewFile: (path: String, text: String) -> Unit,
    onDictate: () -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
    modifier: Modifier = Modifier,
) {
    val busy = controller.busyAction
    Column(modifier.fillMaxWidth().testTag("workstation_ai_panel"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(
                modifier = Modifier.weight(1f).horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                FilterChip(
                    selected = controller.roleOverride == null,
                    onClick = { controller.roleOverride = null },
                    label = { Text("Auto", fontSize = 11.sp) },
                )
                for (role in WorkstationAiRole.entries) {
                    FilterChip(
                        selected = controller.roleOverride == role,
                        onClick = { controller.roleOverride = role },
                        label = { Text(role.label, fontSize = 11.sp, fontFamily = HorusFonts.Mono) },
                        modifier = Modifier.testTag("ai_role_${role.id}"),
                    )
                }
            }
            Text("AI", fontSize = 11.sp, color = HorusPalette.TextMuted)
            Switch(
                checked = aiEnabled,
                onCheckedChange = { onToggleAi() },
                modifier = Modifier.testTag("ai_enabled_switch"),
            )
        }

        Text(
            text = if (aiEnabled) {
                "$selectionSummary · runs on your PC or phone through HORUS or Ollama, never a cloud service"
            } else {
                "AI is off. Nothing is sent until you turn it on."
            },
            fontSize = 11.sp,
            color = HorusPalette.TextMuted,
        )
        reachabilityNote?.let {
            Text(it, fontSize = 11.sp, color = HorusPalette.WarningAmber)
        }

        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            for (action in WorkstationAiAction.entries) {
                if (action == WorkstationAiAction.ASK) continue
                OutlinedButton(
                    onClick = { onRunAction(action) },
                    enabled = aiEnabled && busy == null,
                    modifier = Modifier.testTag("ai_action_${action.id}"),
                ) {
                    Text(action.label, fontSize = 12.sp)
                }
            }
        }

        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            OutlinedTextField(
                value = controller.prompt,
                onValueChange = { controller.prompt = it },
                placeholder = { Text("Ask a question, paste an error to fix, or add instructions", fontSize = 12.sp) },
                maxLines = 4,
                modifier = Modifier.weight(1f).testTag("ai_prompt_input"),
            )
            IconButton(onClick = onDictate) {
                Icon(Icons.Default.Mic, contentDescription = "Dictate with ISIS", tint = HorusPalette.AccentCyan)
            }
            IconButton(
                onClick = { onRunAction(WorkstationAiAction.ASK) },
                enabled = aiEnabled && busy == null && controller.prompt.isNotBlank(),
                modifier = Modifier.testTag("ai_ask_button"),
            ) {
                Icon(Icons.AutoMirrored.Filled.Send, contentDescription = "Ask about this code")
            }
        }

        if (busy != null) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(Modifier.weight(1f)) {
                    Text("${busy.label}…", fontSize = 12.sp, color = HorusPalette.TextSecondary)
                    LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                }
                TextButton(onClick = { controller.cancel() }) { Text("Cancel") }
            }
        }

        controller.error?.let {
            Text(it, fontSize = 12.sp, color = HorusPalette.ErrorRose, modifier = Modifier.testTag("ai_error"))
        }
        controller.notice?.let {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(it, fontSize = 12.sp, color = HorusPalette.VerifiedGreen, modifier = Modifier.weight(1f))
                val undo = controller.undo
                if (undo != null && undo.filePath == activeFilePath) {
                    TextButton(
                        onClick = {
                            onApplyEdit(WorkstationBufferEdit(undo.previousText, undo.previousText.length))
                            controller.undo = null
                            controller.notice = "Put back the text from before."
                        },
                        modifier = Modifier.testTag("ai_undo"),
                    ) { Text("Undo") }
                }
            }
        }

        controller.result?.let { result ->
            WorkstationAiResultCard(
                result = result,
                currentText = currentText,
                existingPaths = existingPaths,
                onApplyEdit = { edit, what ->
                    controller.undo = WorkstationAiUndo(result.request.filePath, currentText)
                    onApplyEdit(edit)
                    controller.result = null
                    controller.notice = what
                },
                onOpenNewFile = { path, text ->
                    onOpenNewFile(path, text)
                    controller.result = null
                    controller.notice = "Opened $path as a new buffer."
                },
                onPromoteSeed = onPromoteSeed,
                onDismiss = { controller.dismiss() },
            )
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun WorkstationAiResultCard(
    result: WorkstationAiResult,
    currentText: String,
    existingPaths: Collection<String>,
    onApplyEdit: (WorkstationBufferEdit, String) -> Unit,
    onOpenNewFile: (String, String) -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
    onDismiss: () -> Unit,
) {
    val context = LocalContext.current
    val request = result.request
    val action = request.action
    val stale = WorkstationAiResults.isStale(request, currentText)
    val newPath = WorkstationAiResults.newFilePath(request, existingPaths)

    Surface(
        shape = RoundedCornerShape(12.dp),
        color = HorusPalette.BgElevated,
        border = BorderStroke(1.dp, HorusPalette.BorderAccent),
        modifier = Modifier.fillMaxWidth().testTag("ai_result_card"),
    ) {
        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "${action.label} · ${request.role.label}",
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 13.sp,
                    color = HorusPalette.TextPrimary,
                    modifier = Modifier.weight(1f),
                )
                StatusBadge(
                    result.route.label,
                    if (result.route.leavesPhone) HorusPalette.AccentCyan else HorusPalette.VerifiedGreen,
                )
            }

            if (action.output == WorkstationAiOutput.PROSE) {
                SelectionContainer { FormattedAiMessage(result.text) }
            } else {
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = HorusPalette.BgCode,
                    border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Box(Modifier.horizontalScroll(rememberScrollState()).padding(10.dp)) {
                        SelectionContainer {
                            Text(
                                result.text,
                                fontFamily = HorusFonts.Mono,
                                fontSize = 12.sp,
                                lineHeight = 18.sp,
                                color = HorusPalette.TextPrimary,
                            )
                        }
                    }
                }
            }

            result.note?.let { Text(it, fontSize = 11.sp, color = HorusPalette.TextMuted) }

            if (WorkstationAiResults.canEditBuffer(action)) {
                if (stale) {
                    Text(
                        "The file changed after you asked, so Replace and Insert below are off. Ask again, or open the answer as a new file.",
                        fontSize = 11.sp,
                        color = HorusPalette.WarningAmber,
                    )
                }
                val replaceLabel = WorkstationAiResults.replaceLabel(request)
                val fileName = request.filePath.substringAfterLast('/')
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    val doReplace = {
                        WorkstationAiResults.replace(request, currentText, result.text)?.let {
                            onApplyEdit(it, "$replaceLabel done in $fileName.")
                        }
                        Unit
                    }
                    val doInsert = {
                        WorkstationAiResults.insertBelow(request, currentText, result.text)?.let {
                            onApplyEdit(it, "Inserted below in $fileName.")
                        }
                        Unit
                    }
                    if (WorkstationAiResults.prefersNewFile(action)) {
                        Button(onClick = { onOpenNewFile(newPath, result.text) }, modifier = Modifier.testTag("ai_new_file")) {
                            Text("New file: ${newPath.substringAfterLast('/')}", fontSize = 12.sp)
                        }
                        OutlinedButton(onClick = doInsert, enabled = !stale, modifier = Modifier.testTag("ai_insert_below")) {
                            Text("Insert below", fontSize = 12.sp)
                        }
                    } else {
                        Button(onClick = doReplace, enabled = !stale, modifier = Modifier.testTag("ai_replace")) {
                            Text(replaceLabel, fontSize = 12.sp)
                        }
                        OutlinedButton(onClick = doInsert, enabled = !stale, modifier = Modifier.testTag("ai_insert_below")) {
                            Text("Insert below", fontSize = 12.sp)
                        }
                        OutlinedButton(onClick = { onOpenNewFile(newPath, result.text) }, modifier = Modifier.testTag("ai_new_file")) {
                            Text("New file", fontSize = 12.sp)
                        }
                    }
                }
            }

            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { copyToClipboard(context, "HORUS ${action.label}", result.text) }) {
                    Text("Copy", fontSize = 12.sp)
                }
                if (action.output == WorkstationAiOutput.PROSE) {
                    TextButton(
                        onClick = {
                            onPromoteSeed(
                                MissionDraftSeed(
                                    title = "${action.label}: ${request.filePath}",
                                    objective = result.text,
                                )
                            )
                        },
                    ) {
                        Text("+ Mission", fontSize = 12.sp)
                    }
                }
                Spacer(Modifier.width(4.dp).weight(1f))
                TextButton(onClick = onDismiss) {
                    Text("Dismiss", fontSize = 12.sp, color = HorusPalette.TextMuted)
                }
            }
        }
    }
}
