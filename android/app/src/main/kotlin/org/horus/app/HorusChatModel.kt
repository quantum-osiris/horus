package org.horus.app

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import java.io.IOException
import java.net.SocketTimeoutException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonPrimitive
import org.osiris.android.sdk.ExecutionAdapterType
import org.osiris.android.sdk.HorusRuntimeSdk
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.str
import org.osiris.android.sdk.strList

internal data class ChatTurn(val question: String, val answer: String, val source: String)
internal class ChatThread {
    var turns by mutableStateOf(emptyList<ChatTurn>())
    var draft by mutableStateOf("")
    var pending by mutableStateOf<String?>(null)
    var issue by mutableStateOf<String?>(null)
    var chosenModel by mutableStateOf<String?>(null)
    internal var neonModel by mutableStateOf<NeonModel?>(null)
    /** File name of a model that runs inside this app, with no server or network. */
    internal var phoneModel by mutableStateOf<String?>(null)
    /** The answer so far, for models that stream. */
    var partial by mutableStateOf("")
    var route: String? = null
    var job: Job? = null
    val title get() = (turns.firstOrNull()?.question ?: pending ?: draft).trim()
        .lineSequence().first().take(60).ifBlank { "New chat" }
}

// Send complete recent pairs in order. Keep system instructions separate from all turn data.
internal fun chatPrompt(turns: List<ChatTurn>, question: String, budget: Int = 12000): String {
    require(question.isNotBlank())
    val current = "User " + JsonPrimitive(question)
    require(current.length <= budget) { "Message exceeds the local context budget." }
    var left = budget - current.length
    val history = ArrayDeque<String>()
    for (turn in turns.asReversed().take(8)) {
        val pair = "User " + JsonPrimitive(turn.question) + "\nAssistant " + JsonPrimitive(turn.answer) + "\n"
        if (pair.length > left) break
        history.addFirst(pair)
        left -= pair.length
    }
    return history.joinToString("") + current
}

internal class ChatUnavailable(val userMessage: String) : IOException(userMessage)
internal data class ChatReply(val answer: String, val source: String, val route: String)

internal fun chatAnswer(raw: String, fixture: Boolean): String {
    if (fixture) throw ChatUnavailable("No live model answered. Check your connection and model.")
    return HorusReasoningFilter.stripAllReasoningBlocks(raw, preserveCodeSpans = true)
        .trim().ifEmpty { throw ChatUnavailable("The model returned an empty answer. Try again.") }
}

internal fun eligibleChatModels(tags: List<String>): List<String> = tags
    .map { HorusRuntimeSdk.sanitizeModelTag(it) }
    .filter { it.isNotEmpty() && !it.contains("embed", ignoreCase = true) }
    .distinct()

internal fun chatModels(coordinator: HorusWorkstationCoordinator): List<String> {
    val (sdk, choice) = coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
    val tags = when {
        sdk != null && choice.target == ExecutionAdapterType.NODE_BETA_REMOTE && choice.endpoint?.paired != true ->
            throw ChatUnavailable("Pair your workstation in Setup.")
        sdk != null -> sdk.models().strList("models")
        choice.useDirectLocalOllama -> HorusRuntimeSdk.localAlphaOllamaTags()
        else -> emptyList()
    }
    return eligibleChatModels(tags)
}

internal fun inferChat(
    coordinator: HorusWorkstationCoordinator,
    prompt: String,
    previous: String?,
    model: String,
): ChatReply {
    val (sdk, choice) = coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
    val endpoint = choice.endpoint
    val route = when {
        sdk != null && endpoint != null && choice.target == ExecutionAdapterType.NODE_BETA_REMOTE ->
            endpoint.fingerprint?.takeIf { it.isNotBlank() }?.let { "beta/$it" }
                ?: throw ChatUnavailable("Pair your workstation before sending this message.")
        sdk != null && endpoint != null -> "alpha/${endpoint.host}/${endpoint.port}"
        choice.useDirectLocalOllama -> "alpha/ollama"
        else -> throw ChatUnavailable("No local model is reachable. Check connections in Setup.")
    }
    if (previous != null && previous != route) {
        throw ChatUnavailable("The connection changed. Restore it or start a new chat to keep this thread private.")
    }
    val system = "You are HORUS in conversation mode. Answer the last User turn. " +
        "The input contains a transcript with JSON-quoted messages. You have no tools, file access or execution authority."
    if (sdk != null) {
        val reply = sdk.infer(prompt = prompt, systemPrompt = system, model = model, maxTokens = 900)
        val answer = chatAnswer(reply.str("text"), reply["is_fixture"] != JsonPrimitive(false))
        val node = if (choice.target == ExecutionAdapterType.NODE_BETA_REMOTE) "Workstation" else "Phone"
        val used = reply.str("model").ifBlank { "Local model" }
        return ChatReply(answer, "$node · $used", route)
    }
    val text = HorusRuntimeSdk.localAlphaOllamaGenerate(prompt = prompt, systemPrompt = system, model = model)
    return ChatReply(chatAnswer(text, false), "Phone · Ollama", route)
}

/** Activity lifetime only. Never bundle chat content into saved state, worker jobs or mission drafts. */
class HorusChatModel : ViewModel() {
    internal var active by mutableStateOf(ChatThread())
        private set
    internal var threads by mutableStateOf(listOf(active))
        private set

    internal fun select(thread: ChatThread) {
        if (thread in threads) active = thread
    }

    internal fun newChat() {
        val empty = threads.firstOrNull { it.turns.isEmpty() && it.draft.isEmpty() && it.pending == null && it.chosenModel == null && it.neonModel == null }
        active = empty ?: ChatThread().also { threads = listOf(it) + threads }
    }

    internal fun close(thread: ChatThread) {
        stop(thread)
        threads = (threads - thread).ifEmpty { listOf(ChatThread()) }
        if (active === thread) active = threads.first()
    }

    internal fun stop(thread: ChatThread) {
        thread.job?.cancel()
        thread.job = null
        thread.pending = null
        thread.partial = ""
        // A blocking network call can finish on the server. Never append its late response.
    }

    internal fun send(worker: CoroutineDispatcher = Dispatchers.IO, infer: suspend (String, String?) -> ChatReply) {
        val thread = active
        val question = thread.draft.trim()
        if (thread.pending != null || question.isBlank()) return
        val prompt = try {
            if (thread.neonModel == null && thread.phoneModel == null) chatPrompt(thread.turns, question) else question
        } catch (_: IllegalArgumentException) {
            thread.issue = "Shorten this message to fit the local context window."
            return
        }
        val route = thread.route
        thread.issue = null
        thread.pending = question
        thread.partial = ""
        threads = listOf(thread) + (threads - thread)
        thread.job = viewModelScope.launch(start = CoroutineStart.LAZY) {
            val owner = coroutineContext[Job]
            try {
                val result = withContext(worker) { infer(prompt, route) }
                if (thread.job === owner) {
                    thread.route = result.route
                    thread.turns = thread.turns + ChatTurn(question, result.answer, result.source)
                    thread.draft = ""
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (thread.job === owner) thread.issue = when (e) {
                    is ChatUnavailable -> e.userMessage
                    is SocketTimeoutException -> "The model timed out. Your draft is still here."
                    else -> "Couldn’t get a response. Check the selected model and connection."
                }
            } finally {
                if (thread.job === owner) {
                    thread.pending = null
                    thread.partial = ""
                    thread.job = null
                }
            }
        }
        thread.job?.start()
    }
}
