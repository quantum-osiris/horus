package org.osiris.android.ime.ai

import android.content.Context
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.Conversation
import com.google.ai.edge.litertlm.ConversationConfig
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import com.google.ai.edge.litertlm.LogSeverity
import com.google.ai.edge.litertlm.Message
import com.google.ai.edge.litertlm.SamplerConfig
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.osiris.android.ime.governance.Sys021TextSanitizer
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

enum class EnhanceIntent(val label: String, val systemPrompt: String) {
    POLISH_PROMPT(
        label = "Polish Prompt",
        systemPrompt = "Rewrite the user's draft into a concise, unambiguous engineering prompt. " +
            "Output ONLY the improved text with zero preamble or markdown fences."
    ),
    SHELL_SYNTHESIS(
        label = "Termux Shell",
        systemPrompt = "Convert the user's intent into a safe POSIX/Termux bash command for " +
            "Android aarch64. Output ONLY the single command line without commentary or backticks."
    ),
    STRICT_GRAMMAR(
        label = "Fix Grammar",
        systemPrompt = "Fix spelling, punctuation, and grammar while preserving technical identifiers " +
            "verbatim. Output ONLY the corrected text."
    )
}

enum class ActiveAccelerator {
    UNINITIALIZED,
    NPU_QNN,
    GPU_OPENCL,
    CPU_XNNPACK,
    UNAVAILABLE
}

data class LocalModelStatus(
    val accelerator: ActiveAccelerator = ActiveAccelerator.UNINITIALIZED,
    val modelFilename: String? = null,
    val ready: Boolean = false,
    val diagnostic: String = "Idle"
)

// Keep an absent model or missing JNI library out of the normal keyboard path.
// A null return means initialization can proceed. Do not mask cancellation or other errors.
internal fun checkModelRuntime(hasModel: Boolean, init: () -> Unit): LocalModelStatus? {
    if (!hasModel) return LocalModelStatus(
        accelerator = ActiveAccelerator.UNAVAILABLE,
        diagnostic = "No local LiteRT model installed."
    )
    return try {
        init()
        null
    } catch (_: LinkageError) {
        LocalModelStatus(
            accelerator = ActiveAccelerator.UNAVAILABLE,
            diagnostic = "Local LiteRT runtime unavailable."
        )
    }
}

class LiteRtAutoEnhanceEngine(private val appContext: Context) {

    // One thread owns the native engine. The keyboard and the app's chat share it, so only one copy
    // of the model is ever in memory.
    private val engineExecutor = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "osiris-litertlm-owner").apply { isDaemon = true }
    }
    private val engineDispatcher = engineExecutor.asCoroutineDispatcher()

    // LiteRT-LM allows one open conversation per engine.
    private val generation = Mutex()

    private var activeEngine: Engine? = null
    private var loadedFor: File? = null
    private var activeConversation: Conversation? = null
    private var activeIsChat = false
    private var idleUnload: ScheduledFuture<*>? = null

    @Volatile
    var status: LocalModelStatus = LocalModelStatus()
        private set

    /**
     * Whether a request can run here, without loading anything. The keyboard asks on every text field,
     * and a model is gigabytes, so loading waits for the first real request.
     */
    fun peek(): LocalModelStatus {
        val now = status
        val file = BrokerAiRuntime.loadOrder(appContext).firstOrNull() ?: return LocalModelStatus(
            accelerator = ActiveAccelerator.UNAVAILABLE, diagnostic = "No local LiteRT model installed."
        )
        return peekStatus(now, file.name)
    }

    suspend fun ensureLoaded(): LocalModelStatus = withContext(engineDispatcher) {
        val order = BrokerAiRuntime.loadOrder(appContext)
        if (activeEngine != null && loadedFor == order.firstOrNull()) return@withContext status
        if (activeConversation != null) return@withContext status // never swap a model mid-answer
        unload()

        checkModelRuntime(order.isNotEmpty()) { Engine.setNativeMinLogSeverity(LogSeverity.ERROR) }?.let {
            status = it
            return@withContext it
        }
        var problem = ""
        for (file in order) {
            for ((accelerator, backend) in backendsFor(file)) {
                try {
                    val candidate = Engine(EngineConfig(
                        modelPath = file.absolutePath,
                        backend = backend,
                        cacheDir = appContext.cacheDir.absolutePath,
                        maxNumTokens = CONTEXT_TOKENS
                    ))
                    try {
                        candidate.initialize()
                    } catch (err: Throwable) {
                        runCatching { candidate.close() }
                        throw err
                    }
                    activeEngine = candidate
                    loadedFor = order.first()
                    status = LocalModelStatus(accelerator, file.name, ready = true,
                        diagnostic = "$accelerator ready (${file.name})")
                    scheduleUnload()
                    return@withContext status
                } catch (err: Throwable) {
                    problem = "$accelerator: ${err.message}"
                }
            }
        }
        status = LocalModelStatus(ActiveAccelerator.UNAVAILABLE, order.first().name, ready = false,
            diagnostic = "The model could not start. $problem")
        status
    }

    private fun backendsFor(file: File): List<Pair<ActiveAccelerator, Backend>> =
        if (BrokerAiRuntime.isNpuModel(file.name)) {
            listOf(ActiveAccelerator.NPU_QNN to Backend.NPU(nativeLibraryDir = appContext.applicationInfo.nativeLibraryDir))
        } else {
            listOf(ActiveAccelerator.GPU_OPENCL to Backend.GPU(), ActiveAccelerator.CPU_XNNPACK to Backend.CPU())
        }

    fun streamAutoEnhance(
        rawDraft: String,
        intent: EnhanceIntent
    ): Flow<String> = streamWithSystemPrompt(rawDraft, intent.systemPrompt)

    fun streamWithSystemPrompt(
        rawDraft: String,
        systemPrompt: String
    ): Flow<String> = channelFlow {
        val sanitized = Sys021TextSanitizer.sanitize(rawDraft).cleanText.trim()
        require(sanitized.isNotEmpty()) { "Select or type text before running Auto Enhance." }
        generate(
            ConversationConfig(
                systemInstruction = Contents.of(systemPrompt),
                samplerConfig = SamplerConfig(topK = 20, topP = 0.90, temperature = 0.25)
            ),
            sanitized, isChat = false
        ) { send(it) }
    }

    /** One chat answer, streamed as the whole text so far. [history] is question and answer pairs. */
    fun streamChat(
        systemPrompt: String,
        history: List<Pair<String, String>>,
        question: String
    ): Flow<String> = channelFlow {
        generate(
            ConversationConfig(
                systemInstruction = Contents.of(systemPrompt),
                initialMessages = history.flatMap { (asked, answered) ->
                    listOf(Message.user(asked), Message.model(answered))
                },
                samplerConfig = SamplerConfig(topK = 64, topP = 0.95, temperature = 0.7)
            ),
            question, isChat = true
        ) { send(it) }
    }

    private suspend fun generate(
        config: ConversationConfig, text: String, isChat: Boolean, emit: suspend (String) -> Unit
    ) = generation.withLock {
        withContext(engineDispatcher) {
            val currentStatus = ensureLoaded()
            val engine = activeEngine ?: throw IllegalStateException(currentStatus.diagnostic)
            idleUnload?.cancel(false)
            try {
                engine.createConversation(config).use { conversation ->
                    activeConversation = conversation
                    activeIsChat = isChat
                    var finished = false
                    try {
                        val acc = StringBuilder()
                        conversation.sendMessageStream(Contents.of(text)).collect { chunk ->
                            acc.append(chunk.toString())
                            emit(acc.toString().trim())
                        }
                        finished = true
                    } finally {
                        // close() waits for a running answer, so stop it first.
                        if (!finished) runCatching { conversation.cancelProcess() }
                        activeConversation = null
                    }
                }
            } finally {
                scheduleUnload()
            }
        }
    }

    /** Stop the keyboard's own request. Hiding the keyboard must not cut off an answer in the app's chat. */
    suspend fun cancelInFlight() = withContext(engineDispatcher) {
        if (!activeIsChat) runCatching { activeConversation?.cancelProcess() }
        Unit
    }

    /** Give the memory back now, unless an answer is still running. */
    fun releaseMemory() {
        engineExecutor.execute { if (activeConversation == null) unload() }
    }

    private fun scheduleUnload() {
        idleUnload?.cancel(false)
        idleUnload = engineExecutor.schedule(
            { if (activeConversation == null) unload() }, IDLE_MINUTES, TimeUnit.MINUTES
        )
    }

    private fun unload() {
        val engine = activeEngine ?: return
        activeEngine = null
        loadedFor = null
        status = LocalModelStatus()
        runCatching { engine.close() }
    }

    companion object {
        /** Prompt, history and answer together. Edge Gallery ships the same limit for these models. */
        const val CONTEXT_TOKENS = 4000
        private const val IDLE_MINUTES = 5L

        /** A model that failed stays unavailable until another is chosen. One not loaded yet is usable. */
        internal fun peekStatus(now: LocalModelStatus, modelFilename: String): LocalModelStatus = when {
            now.ready -> now
            now.accelerator == ActiveAccelerator.UNAVAILABLE && now.modelFilename == modelFilename -> now
            else -> LocalModelStatus(ActiveAccelerator.UNINITIALIZED, modelFilename, ready = true,
                diagnostic = "Loads on first use.")
        }
    }
}
