package org.osiris.android.ime.ai

import android.content.Context
import org.osiris.android.ime.ai.LiteRtAutoEnhanceEngine
import java.io.File

/**
 * Phase-4 broker-hosted AI engine singleton. The LiteRT-LM engine is owned by the
 * `org.osiris.android` broker process ([OsirisBrokerService] eagerly instantiates
 * it via [getOrCreate]) — never inside a detached Compose UI — so model weights,
 * the NPU→GPU→CPU delegate cascade, and ephemeral session state stay inside the
 * broker boundary and respect EdgeMemoryAndProfilingGuard.
 */
object BrokerAiRuntime {

    @Volatile
    private var engine: LiteRtAutoEnhanceEngine? = null

    fun getOrCreate(context: Context): LiteRtAutoEnhanceEngine {
        engine?.let { return it }
        synchronized(this) {
            engine?.let { return it }
            val appCtx = context.applicationContext ?: context
            val created = LiteRtAutoEnhanceEngine(appCtx)
            engine = created
            return created
        }
    }

    /** Phase-4.1 model discovery: both internal and app-specific external models dirs. */
    fun modelDiscoveryDirs(context: Context): List<File> {
        val appCtx = context.applicationContext ?: context
        return listOfNotNull(
            File(appCtx.filesDir, "models"),
            appCtx.getExternalFilesDir("models")
        )
    }

    /** All staged `.litertlm` bundles (adb push into either discovery dir). */
    fun discoverLitertLmModels(context: Context): List<File> =
        modelDiscoveryDirs(context)
            .flatMap { dir -> dir.listFiles()?.toList().orEmpty() }
            .filter { it.isFile && it.extension.equals("litertlm", ignoreCase = true) }
            .sortedBy { it.name }

    /** Target file for a SAF-imported `.litertlm` model. */
    fun importTarget(context: Context, displayName: String): File {
        val safe = displayName.substringAfterLast('/').ifBlank { "model.litertlm" }
        val dir = File(context.applicationContext?.filesDir ?: context.filesDir, "models")
        dir.mkdirs()
        return File(dir, safe)
    }
}
