package org.osiris.android.ime.ai

import android.content.Context
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.Conversation
import com.google.ai.edge.litertlm.ConversationConfig
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import com.google.ai.edge.litertlm.LogSeverity
import com.google.ai.edge.litertlm.SamplerConfig
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.withContext
import org.osiris.android.ime.governance.Sys021TextSanitizer
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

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

    private val engineExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "osiris-litertlm-owner").apply { isDaemon = true }
    }
    private val engineDispatcher = engineExecutor.asCoroutineDispatcher()

    private var activeEngine: Engine? = null
    private var activeConversation: Conversation? = null
    private val isClosed = AtomicBoolean(false)

    @Volatile
    var status: LocalModelStatus = LocalModelStatus()
        private set

    companion object {
        private val NPU_CANDIDATE_MODELS = listOf(
            "Gemma3-1B-IT_q4_npu.litertlm",
            "Qwen2.5-1.5B-Instruct_npu.litertlm"
        )
        private val GPU_CPU_CANDIDATE_MODELS = listOf(
            "Gemma3-1B-IT.litertlm",
            "Qwen3-0.6B.litertlm"
        )
    }

    suspend fun ensureLoaded(): LocalModelStatus = withContext(engineDispatcher) {
        if (isClosed.get()) return@withContext status
        if (activeEngine != null && status.ready) return@withContext status

        val modelDir = File(appContext.filesDir, "models").apply { mkdirs() }
        val nativeLibDir = appContext.applicationInfo.nativeLibraryDir

        val npuModel = NPU_CANDIDATE_MODELS.map { File(modelDir, it) }.firstOrNull { it.isFile }
        val generalModel = (GPU_CPU_CANDIDATE_MODELS.map { File(modelDir, it) } +
            (modelDir.listFiles()?.filter { it.extension == "litertlm" }.orEmpty()))
            .firstOrNull { it.isFile }

        val unavailable = checkModelRuntime(npuModel != null || generalModel != null) {
            Engine.setNativeMinLogSeverity(LogSeverity.ERROR)
        }
        if (unavailable != null) {
            status = unavailable
            return@withContext unavailable
        }
        if (npuModel != null) {
            try {
                val cfg = EngineConfig(
                    modelPath = npuModel.absolutePath,
                    backend = Backend.NPU(nativeLibraryDir = nativeLibDir),
                    cacheDir = appContext.cacheDir.absolutePath,
                    maxNumTokens = 1536
                )
                val candidate = Engine(cfg)
                candidate.initialize()
                activeEngine = candidate
                status = LocalModelStatus(
                    accelerator = ActiveAccelerator.NPU_QNN,
                    modelFilename = npuModel.name,
                    ready = true,
                    diagnostic = "Snapdragon NPU ready (${npuModel.name})"
                )
                return@withContext status
            } catch (_: Throwable) {
            }
        }

        if (generalModel == null) {
            status = LocalModelStatus(accelerator = ActiveAccelerator.UNAVAILABLE,
                diagnostic = "NPU initialization failed and no fallback model is installed.")
            return@withContext status
        }

        try {
            val gpuCfg = EngineConfig(
                modelPath = generalModel.absolutePath,
                backend = Backend.GPU(),
                cacheDir = appContext.cacheDir.absolutePath,
                maxNumTokens = 1536
            )
            val gpuCandidate = Engine(gpuCfg)
            gpuCandidate.initialize()
            activeEngine = gpuCandidate
            status = LocalModelStatus(
                accelerator = ActiveAccelerator.GPU_OPENCL,
                modelFilename = generalModel.name,
                ready = true,
                diagnostic = "Adreno GPU OpenCL ready (${generalModel.name})"
            )
            return@withContext status
        } catch (_: Throwable) {
        }

        try {
            val cpuCfg = EngineConfig(
                modelPath = generalModel.absolutePath,
                backend = Backend.CPU(),
                cacheDir = appContext.cacheDir.absolutePath,
                maxNumTokens = 1536
            )
            val cpuCandidate = Engine(cpuCfg)
            cpuCandidate.initialize()
            activeEngine = cpuCandidate
            status = LocalModelStatus(
                accelerator = ActiveAccelerator.CPU_XNNPACK,
                modelFilename = generalModel.name,
                ready = true,
                diagnostic = "ARM64 CPU XNNPACK ready (${generalModel.name})"
            )
        } catch (err: Throwable) {
            status = LocalModelStatus(
                accelerator = ActiveAccelerator.UNAVAILABLE,
                modelFilename = generalModel.name,
                ready = false,
                diagnostic = "LiteRT-LM init failed: ${err.message}"
            )
        }
        status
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

        withContext(engineDispatcher) {
            val currentStatus = ensureLoaded()
            val engine = activeEngine
                ?: throw IllegalStateException(currentStatus.diagnostic)

            val convConfig = ConversationConfig(
                systemInstruction = Contents.of(systemPrompt),
                samplerConfig = SamplerConfig(
                    topK = 20,
                    topP = 0.90,
                    temperature = 0.25
                )
            )

            engine.createConversation(convConfig).use { conversation ->
                activeConversation = conversation
                try {
                    val acc = StringBuilder()
                    conversation.sendMessageAsync(Contents.of(sanitized)).collect { chunk ->
                        acc.append(chunk.toString())
                        send(acc.toString().trim())
                    }
                } finally {
                    activeConversation = null
                }
            }
        }
    }

    suspend fun cancelInFlight() = withContext(engineDispatcher) {
        try {
            activeConversation?.cancelProcess()
        } catch (_: Throwable) {
        }
    }

    fun shutdown() {
        if (!isClosed.compareAndSet(false, true)) return
        engineExecutor.execute {
            try {
                activeConversation?.cancelProcess()
            } catch (_: Throwable) {
            }
            activeConversation = null
            val eng = activeEngine
            activeEngine = null
            try {
                eng?.close()
            } catch (_: Throwable) {
            }
        }
        engineExecutor.shutdown()
    }
}
