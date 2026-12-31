package org.horus.app

import android.app.DownloadManager
import android.content.Context
import android.net.Uri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import java.io.File
import java.security.MessageDigest
import java.util.Locale
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.osiris.android.ime.ai.ActiveAccelerator
import org.osiris.android.ime.ai.BrokerAiRuntime

internal const val PHONE_ROUTE = "phone/litert"

/**
 * A model that runs inside HORUS. The entries, pinned commits and sizes come from Google AI Edge
 * Gallery's model list (Apache-2.0). Only models that download without an account are listed; any other
 * `.litertlm` file can be added with Import in the keyboard settings.
 */
internal data class PhoneModel(
    val name: String, val file: String, val repo: String, val commit: String, val bytes: Long, val sha256: String,
) {
    val url get() = "https://huggingface.co/$repo/resolve/$commit/$file"
}

internal val phoneCatalog = listOf(
    PhoneModel("Gemma 4 E2B", "gemma-4-E2B-it.litertlm", "litert-community/gemma-4-E2B-it-litert-lm",
        "6e5c4f1e395deb959c494953478fa5cec4b8008f", 2_588_147_712,
        "181938105e0eefd105961417e8da75903eacda102c4fce9ce90f50b97139a63c"),
    PhoneModel("Qwen 2.5 1.5B", "Qwen2.5-1.5B-Instruct_multi-prefill-seq_q8_ekv4096.litertlm",
        "litert-community/Qwen2.5-1.5B-Instruct", "5e6e7a58d03777898b31330a15d2e0a5a9107de3", 1_597_922_856,
        "c4a9b7289365ab80fe599b844b77ad253eb3c53fb0e5d963d699146a6f01255e"),
)

internal fun phoneModelName(file: String): String =
    phoneCatalog.firstOrNull { it.file == file }?.name ?: file.removeSuffix(".litertlm")

internal fun gigabytes(bytes: Long): String = String.format(Locale.US, "%.1f GB", bytes / 1e9)

/** The newest whole question and answer pairs that fit beside the question in the model's context. */
internal fun phoneHistory(turns: List<ChatTurn>, question: String, budget: Int = 8000): List<Pair<String, String>> {
    if (question.length > budget) throw ChatUnavailable("Shorten this message to fit the model on this phone.")
    var left = budget - question.length
    return turns.asReversed()
        .takeWhile { left -= it.question.length + it.answer.length; left >= 0 }
        .asReversed().map { it.question to it.answer }
}

private const val PHONE_SYSTEM =
    "You are HORUS, running on the user's phone. Answer directly and briefly. You have no tools or file access."

internal suspend fun phoneReply(
    context: Context, turns: List<ChatTurn>, question: String, previous: String?, file: String,
    onPartial: (String) -> Unit,
): ChatReply {
    if (previous != null && previous != PHONE_ROUTE) {
        throw ChatUnavailable("Start a new chat to use the model on this phone.")
    }
    val history = phoneHistory(turns, question)
    BrokerAiRuntime.chooseModel(context, file)
    val engine = BrokerAiRuntime.getOrCreate(context)
    val status = engine.ensureLoaded()
    if (!status.ready) throw ChatUnavailable(status.diagnostic)
    var text = ""
    try {
        engine.streamChat(PHONE_SYSTEM, history, question).collect {
            text = it
            onPartial(it)
        }
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        throw ChatUnavailable("The model on this phone stopped: ${e.message?.take(160) ?: "unknown error"}")
    }
    val chip = when (status.accelerator) {
        ActiveAccelerator.NPU_QNN -> "NPU"
        ActiveAccelerator.GPU_OPENCL -> "GPU"
        else -> "CPU"
    }
    return ChatReply(chatAnswer(text, false), "This phone · ${phoneModelName(status.modelFilename ?: file)} · $chip",
        PHONE_ROUTE)
}

internal sealed interface DownloadState {
    data object None : DownloadState
    data class Running(val done: Long, val total: Long, val note: String) : DownloadState
    data object Checking : DownloadState
    data class Failed(val message: String) : DownloadState
}

internal object PhoneModels {
    private const val PREFS = "phone_models"
    private const val CHAT = "chat_on_phone"

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private fun manager(context: Context) = context.getSystemService(DownloadManager::class.java)
    private fun directory(context: Context) = context.getExternalFilesDir("models")
    private fun part(context: Context, model: PhoneModel) = File(directory(context), model.file + ".part")

    fun installed(context: Context): List<String> =
        BrokerAiRuntime.discoverLitertLmModels(context).map { it.name }.distinct()

    fun setChatDefault(context: Context, onPhone: Boolean) =
        prefs(context).edit().putBoolean(CHAT, onPhone).apply()

    /** The model new chats start with, or null when none is installed or the operator picked another one. */
    fun chatDefault(context: Context): String? =
        if (prefs(context).getBoolean(CHAT, true)) BrokerAiRuntime.loadOrder(context).firstOrNull()?.name else null

    // Locked together, so a status check that started earlier cannot cancel a download that has just begun.
    @Synchronized
    fun download(context: Context, model: PhoneModel) {
        cancel(context, model)
        val request = DownloadManager.Request(Uri.parse(model.url))
            .setTitle("HORUS · ${model.name}")
            .setDescription("Model for this phone, ${gigabytes(model.bytes)}")
            .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE)
            .setAllowedOverMetered(false)
            .setDestinationInExternalFilesDir(context, "models", model.file + ".part")
        prefs(context).edit().putLong(model.file, manager(context).enqueue(request)).apply()
    }

    @Synchronized
    fun cancel(context: Context, model: PhoneModel) {
        val id = prefs(context).getLong(model.file, -1)
        if (id >= 0) manager(context).remove(id)
        prefs(context).edit().remove(model.file).apply()
        part(context, model).delete()
    }

    /** Android runs the download, so it continues with HORUS closed. This reports it and finishes it. */
    @Synchronized
    fun poll(context: Context, model: PhoneModel, onChecking: () -> Unit): DownloadState {
        val id = prefs(context).getLong(model.file, -1)
        if (id < 0) return DownloadState.None
        manager(context).query(DownloadManager.Query().setFilterById(id))?.use { row ->
            if (!row.moveToFirst()) return@use
            fun number(column: String) = row.getLong(row.getColumnIndexOrThrow(column))
            val reason = number(DownloadManager.COLUMN_REASON).toInt()
            return when (number(DownloadManager.COLUMN_STATUS).toInt()) {
                DownloadManager.STATUS_SUCCESSFUL -> { onChecking(); finish(context, model) }
                DownloadManager.STATUS_FAILED -> {
                    cancel(context, model)
                    DownloadState.Failed(if (reason == DownloadManager.ERROR_INSUFFICIENT_SPACE)
                        "Not enough free space." else "The download failed ($reason). Try again.")
                }
                else -> DownloadState.Running(number(DownloadManager.COLUMN_BYTES_DOWNLOADED_SO_FAR), model.bytes,
                    if (reason == DownloadManager.PAUSED_QUEUED_FOR_WIFI) "Waiting for Wi-Fi" else "Downloading")
            }
        }
        cancel(context, model) // removed from Android's download list
        return DownloadState.None
    }

    private fun finish(context: Context, model: PhoneModel): DownloadState {
        val part = part(context, model)
        val digest = MessageDigest.getInstance("SHA-256")
        if (part.length() == model.bytes) part.inputStream().use { input ->
            val buffer = ByteArray(1 shl 20)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                digest.update(buffer, 0, read)
            }
        }
        val good = digest.digest().joinToString("") { "%02x".format(it) } == model.sha256 &&
            part.renameTo(File(directory(context), model.file))
        val id = prefs(context).getLong(model.file, -1)
        prefs(context).edit().remove(model.file).apply()
        if (!good) {
            manager(context).remove(id)
            part.delete()
            return DownloadState.Failed("The downloaded file was damaged. Try again.")
        }
        return DownloadState.None
    }
}

@Composable
internal fun PhoneModelChoices(selected: String?, choose: (String) -> Unit) {
    val context = LocalContext.current.applicationContext
    val scope = rememberCoroutineScope()
    var installed by remember { mutableStateOf<List<String>?>(null) }
    val downloads = remember { mutableStateMapOf<String, DownloadState>() }
    LaunchedEffect(Unit) {
        while (true) {
            withContext(Dispatchers.IO) {
                phoneCatalog.forEach { model ->
                    val state = PhoneModels.poll(context, model) { downloads[model.file] = DownloadState.Checking }
                    // Keep a failure on screen until the operator tries again.
                    if (state != DownloadState.None || downloads[model.file] !is DownloadState.Failed) {
                        downloads[model.file] = state
                    }
                }
                installed = PhoneModels.installed(context)
            }
            delay(1000)
        }
    }
    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("On this phone", style = MaterialTheme.typography.titleMedium)
        Text("Runs inside HORUS and works offline. The keyboard's AI buttons use the same model.",
            color = HorusPalette.TextSecondary, style = MaterialTheme.typography.bodySmall)
        val ready = installed ?: run { LinearProgressIndicator(Modifier.fillMaxWidth()); return@Column }
        ready.forEach { file ->
            Text(phoneModelName(file), color = if (file == selected) HorusPalette.AccentCyan else HorusPalette.TextPrimary,
                modifier = Modifier.fillMaxWidth().clickable {
                    BrokerAiRuntime.chooseModel(context, file)
                    PhoneModels.setChatDefault(context, true)
                    choose(file)
                }.padding(vertical = 14.dp))
        }
        phoneCatalog.filter { it.file !in ready }.forEach { model ->
            val state = downloads[model.file] ?: DownloadState.None
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(model.name, color = HorusPalette.TextSecondary)
                    Text(when (state) {
                        is DownloadState.Running -> "${state.note} · ${gigabytes(state.done)} of ${gigabytes(state.total)}"
                        DownloadState.Checking -> "Checking the file…"
                        is DownloadState.Failed -> state.message
                        DownloadState.None -> "${gigabytes(model.bytes)} · Wi-Fi only"
                    }, style = MaterialTheme.typography.bodySmall,
                        color = if (state is DownloadState.Failed) HorusPalette.WarningAmber else HorusPalette.TextSecondary)
                }
                when (state) {
                    is DownloadState.Running -> TextButton(onClick = {
                        scope.launch(Dispatchers.IO) { PhoneModels.cancel(context, model) }
                    }) { Text("Cancel") }
                    DownloadState.Checking -> Unit
                    else -> OutlinedButton(onClick = {
                        downloads[model.file] = DownloadState.None
                        scope.launch(Dispatchers.IO) { PhoneModels.download(context, model) }
                    }) { Text("Download") }
                }
            }
        }
    }
}
