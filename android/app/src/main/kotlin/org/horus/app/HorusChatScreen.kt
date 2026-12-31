package org.horus.app

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.History
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun HorusChatScreen(
    coordinator: HorusWorkstationCoordinator,
    onOpenSettings: () -> Unit,
    onOpenPalette: () -> Unit,
    model: HorusChatModel = viewModel(),
) {
    var history by remember { mutableStateOf(false) }
    val thread = model.active
    val sending = thread.pending != null
    var picker by remember { mutableStateOf(false) }
    var toRemove by remember { mutableStateOf<ChatThread?>(null) }
    val defaultModel = remember(coordinator) { coordinator.prefs.primaryModel }
    val selectedModel = thread.chosenModel ?: defaultModel
    val neon = thread.neonModel
    val app = LocalContext.current.applicationContext
    val focus = LocalFocusManager.current
    val phone = thread.phoneModel
    LaunchedEffect(thread) {
        // A new chat keeps using the phone once the operator has picked it.
        if (thread.route == null && thread.chosenModel == null && thread.neonModel == null) {
            thread.phoneModel = withContext(Dispatchers.IO) { PhoneModels.chatDefault(app) }
        }
    }
    val preferred = phone?.let { "This phone · ${phoneModelName(it)}" }
        ?: neon?.let { "Neon · ${it.name}" } ?: selectedModel.ifBlank { "Automatic" }
    Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
        Surface(color = HorusPalette.BgCard) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 6.dp, vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = { history = true }) {
                    Icon(Icons.Default.History, contentDescription = "Recent chats")
                }
                Column(Modifier.weight(1f).clickable(enabled = !sending, onClickLabel = "Choose chat model") { picker = true }
                    .heightIn(min = 48.dp).padding(horizontal = 6.dp), verticalArrangement = Arrangement.Center) {
                    Text("Chat", fontFamily = HorusFonts.Display, fontWeight = FontWeight.Bold)
                    Text(preferred, style = MaterialTheme.typography.bodySmall, color = HorusPalette.AccentCyan,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                IconButton(onClick = onOpenPalette) {
                    Icon(Icons.Default.Search, contentDescription = "Search commands")
                }
                IconButton(onClick = model::newChat, modifier = Modifier.testTag("chat_new")) {
                    Icon(Icons.Default.Add, contentDescription = "New chat")
                }
            }
        }
        if (neon != null) {
            Text("Cloud · current message only · ${neon.price}", color = HorusPalette.WarningAmber,
                style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(horizontal = 12.dp, vertical = 4.dp))
        }
        key(thread) {
            val list = rememberLazyListState()
            LaunchedEffect(thread.turns.size, sending, thread.issue) {
                if (sending || thread.issue != null || thread.turns.isNotEmpty()) {
                    val index = if (sending || thread.issue != null) thread.turns.size else thread.turns.lastIndex
                    list.scrollToItem(index)
                }
            }
            LazyColumn(
                modifier = Modifier.weight(1f).widthIn(max = 760.dp).fillMaxWidth().testTag("chat_history"),
                state = list,
                contentPadding = PaddingValues(16.dp),
                verticalArrangement = Arrangement.spacedBy(24.dp),
            ) {
                if (thread.turns.isEmpty() && !sending && thread.issue == null) {
                    item {
                        Column(Modifier.fillParentMaxHeight().fillMaxWidth(), verticalArrangement = Arrangement.Center,
                            horizontalAlignment = Alignment.CenterHorizontally) {
                            Text("What can I help with?", style = MaterialTheme.typography.headlineSmall,
                                fontFamily = HorusFonts.Display)
                            Spacer(Modifier.height(10.dp))
                            Text(if (phone != null) "Runs on this phone and works offline. Nothing is sent anywhere."
                                else if (neon == null) "No tools run here. HORUS nodes may retain messages in receipts."
                                else "Neon may retain prompts. Do not share secrets or private work.", color = HorusPalette.TextSecondary,
                                style = MaterialTheme.typography.bodySmall)
                            if (phone == null) TextButton(onClick = { picker = true }) { Text("Use a model on this phone") }
                        }
                    }
                }
                items(thread.turns) { turn ->
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Question(turn.question)
                        Text(turn.source, style = MaterialTheme.typography.labelMedium, color = HorusPalette.AccentCyan)
                        FormattedAiMessage(turn.answer)
                    }
                }
                thread.pending?.let { question ->
                    item {
                        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Question(question)
                            if (thread.partial.isNotEmpty()) FormattedAiMessage(thread.partial)
                            LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                            if (thread.partial.isEmpty()) Text(
                                if (phone != null) "Starting the model on this phone. The first answer takes longer."
                                else "Waiting for HORUS…", color = HorusPalette.TextSecondary)
                        }
                    }
                }
                thread.issue?.let { issue ->
                    item {
                        Column {
                            Text(issue, color = MaterialTheme.colorScheme.error)
                            TextButton(onClick = onOpenSettings) { Text("Check setup") }
                        }
                    }
                }
            }
            Row(
                modifier = Modifier.widthIn(max = 760.dp).fillMaxWidth().padding(12.dp),
                verticalAlignment = Alignment.Bottom,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                OutlinedTextField(
                    value = if (sending) "" else thread.draft,
                    onValueChange = { if (thread.pending == null) { thread.draft = it; thread.issue = null } },
                    placeholder = { Text(if (sending) "Waiting…" else "Message HORUS") },
                    readOnly = sending,
                    maxLines = 4,
                    shape = RoundedCornerShape(18.dp),
                    modifier = Modifier.weight(1f).testTag("chat_composer"),
                )
                FilledIconButton(
                    onClick = {
                        if (sending) model.stop(thread)
                        else if (thread === model.active) {
                            focus.clearFocus() // the keyboard would cover the answer
                            model.send { prompt, route ->
                                if (phone != null) phoneReply(app, thread.turns, prompt, route, phone) { thread.partial = it }
                                else if (neon == null) inferChat(coordinator, prompt, route, selectedModel)
                                else gatewayReply(NeonGateway.request(app, gatewayPayload(prompt, route, neon)), neon)
                            }
                        }
                    },
                    enabled = sending || thread.draft.isNotBlank(),
                    modifier = Modifier.padding(bottom = 4.dp).size(48.dp).testTag("chat_send_stop"),
                ) {
                    if (sending) Icon(Icons.Default.Stop, contentDescription = "Stop waiting")
                    else Icon(Icons.AutoMirrored.Filled.Send, contentDescription = "Send")
                }
            }
        }
    }
    if (history) {
        ModalBottomSheet(onDismissRequest = { history = false }, containerColor = HorusPalette.BgCard) {
            LazyColumn(Modifier.fillMaxWidth().weight(1f, fill = false), contentPadding = PaddingValues(16.dp)) {
                item {
                    Text("Recent chats", style = MaterialTheme.typography.titleLarge)
                    Text("On this screen until the session ends. Node receipts are separate.", color = HorusPalette.TextSecondary)
                    TextButton(onClick = { model.newChat(); history = false }) { Text("New chat") }
                }
                items(model.threads) { other ->
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text(other.title, maxLines = 2, overflow = TextOverflow.Ellipsis,
                            color = if (other === thread) HorusPalette.AccentCyan else HorusPalette.TextPrimary,
                            modifier = Modifier.weight(1f).clickable { model.select(other); history = false }
                                .padding(vertical = 14.dp))
                        IconButton(onClick = { toRemove = other }) {
                            Icon(Icons.Default.Delete, contentDescription = "Remove chat from this session")
                        }
                    }
                }
            }
        }
    }
    toRemove?.let { target ->
        AlertDialog(
            onDismissRequest = { toRemove = null },
            title = { Text("Remove this chat?") },
            text = { Text("This removes the chat and its draft from this session. Inference receipts on the node remain.") },
            confirmButton = {
                TextButton(onClick = { model.close(target); toRemove = null }) { Text("Remove") }
            },
            dismissButton = { TextButton(onClick = { toRemove = null }) { Text("Cancel") } },
        )
    }
    if (picker) {
        var options by remember { mutableStateOf<List<String>?>(null) }
        LaunchedEffect(coordinator) {
            options = try {
                withContext(Dispatchers.IO) { chatModels(coordinator) }
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (_: Exception) {
                emptyList()
            }
        }
        ModalBottomSheet(onDismissRequest = { picker = false }, containerColor = HorusPalette.BgCard) {
            LazyColumn(Modifier.fillMaxWidth().weight(1f, fill = false), contentPadding = PaddingValues(16.dp)) {
                item {
                    Text("Model for this chat", style = MaterialTheme.typography.titleLarge)
                    if (thread.route != null) Text("Start a new chat to switch between this phone, your PC and the cloud.",
                        color = HorusPalette.TextSecondary, style = MaterialTheme.typography.bodySmall)
                    if (thread.route == null || thread.route == PHONE_ROUTE) {
                        PhoneModelChoices(phone) { file ->
                            thread.phoneModel = file
                            thread.neonModel = null
                            thread.chosenModel = null
                            picker = false
                        }
                        HorizontalDivider()
                    }
                    TextButton(enabled = thread.route != NEON_ROUTE && thread.route != PHONE_ROUTE, onClick = {
                        PhoneModels.setChatDefault(app, false)
                        thread.phoneModel = null; thread.neonModel = null; thread.chosenModel = null; picker = false
                    }) {
                        Text("Use default · " + defaultModel.ifBlank { "Automatic" })
                    }
                    if (options == null) LinearProgressIndicator(Modifier.fillMaxWidth())
                    else if (options.isNullOrEmpty()) Text("No models listed. Check your connection in Setup.")
                }
                if (thread.route == null || thread.route == NEON_ROUTE) {
                    item {
                        NeonChoices(neon, onSetup = { picker = false; onOpenSettings() }) { selection ->
                            PhoneModels.setChatDefault(app, false)
                            thread.phoneModel = null
                            thread.neonModel = selection
                            thread.chosenModel = null
                            picker = false
                        }
                    }
                }
                items(if (thread.route == NEON_ROUTE || thread.route == PHONE_ROUTE) emptyList() else options.orEmpty()) { tag ->
                    Text(tag, color = if (phone == null && neon == null && tag == selectedModel) HorusPalette.AccentCyan else HorusPalette.TextPrimary,
                        modifier = Modifier.fillMaxWidth().clickable {
                            PhoneModels.setChatDefault(app, false)
                            thread.phoneModel = null; thread.neonModel = null; thread.chosenModel = tag; picker = false
                        }
                            .padding(vertical = 14.dp))
                }
                item {
                    TextButton(onClick = { picker = false; onOpenSettings() }) { Text("Connections and defaults") }
                }
            }
        }
    }
}

@Composable
private fun Question(text: String) {
    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterEnd) {
        Surface(shape = RoundedCornerShape(18.dp, 18.dp, 4.dp, 18.dp), color = HorusPalette.BgInteractive) {
            SelectionContainer { Text(text, Modifier.padding(14.dp), color = HorusPalette.TextPrimary) }
        }
    }
}
