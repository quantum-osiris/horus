package org.osiris.android.ime.ai

import android.content.Context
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

    @Synchronized
    fun getOrCreate(context: Context): LiteRtAutoEnhanceEngine {
        engine?.let { return it }
        return LiteRtAutoEnhanceEngine(context.applicationContext ?: context).also { engine = it }
    }

    private const val PREFS = "phone_models"
    private const val CHOSEN = "chosen"

    /** The model the operator picked for this phone. The keyboard and the app's chat both use it. */
    fun chosenModel(context: Context): String? =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(CHOSEN, null)

    fun chooseModel(context: Context, filename: String) =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(CHOSEN, filename).apply()

    fun isNpuModel(name: String): Boolean = name.contains("npu", ignoreCase = true)

    fun loadOrder(context: Context): List<File> =
        loadOrder(discoverLitertLmModels(context), chosenModel(context))

    /** The chosen model first, then an NPU build, then the first model that runs on GPU or CPU. */
    internal fun loadOrder(installed: List<File>, chosen: String?): List<File> = listOfNotNull(
        installed.firstOrNull { it.name == chosen },
        installed.firstOrNull { isNpuModel(it.name) },
        installed.firstOrNull { !isNpuModel(it.name) }
    ).distinct()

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
