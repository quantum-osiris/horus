package org.osiris.android.ime.context

import android.Manifest
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.ContentResolver
import android.content.ContentUris
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.pdf.PdfRenderer
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.provider.MediaStore
import android.provider.OpenableColumns
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.latin.TextRecognizerOptions
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.osiris.android.ime.prefs.ImeConfig
import java.io.File
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import kotlin.coroutines.resume

const val TERMUX_RUN_PERMISSION = "com.termux.permission.RUN_COMMAND"

/** Reads screenshots, picked files and Termux for Enhance, and keeps the result on the [shelfStore]. */
class PhoneContextSources(
    private val context: Context,
    private val scope: CoroutineScope,
    private val config: () -> ImeConfig,
    private val shelfStore: ContextShelf = ContextShelf.shared
) : ContextSources {
    private val rule = RefreshRule()
    override val shelf: StateFlow<ShelfState> get() = shelfStore.state

    override fun items(): List<ContextItem> = shelfStore.items()

    private fun allowed(permission: String) =
        context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    private fun slotsDue(surface: EnhanceSurface, repoAsked: Boolean) = rule.slotsDue(
        surface, repoAsked,
        mayReadScreenshots = config().enhanceUsesScreenshots && allowed(Manifest.permission.READ_MEDIA_IMAGES),
        mayReadRepo = config().enhanceUsesRepo && allowed(TERMUX_RUN_PERMISSION),
        state = shelf.value
    )

    override fun due(surface: EnhanceSurface, repoAsked: Boolean) = slotsDue(surface, repoAsked).isNotEmpty()

    override suspend fun refresh(surface: EnhanceSurface, repoAsked: Boolean): Unit = coroutineScope {
        val due = slotsDue(surface, repoAsked)
        due.forEach(rule::tried)
        if (ShelfSlot.SCREENSHOT in due) launch { readScreenshot(ScreenshotReader.AUTO_MAX_AGE_MS, asked = false) }
        // GitHub needs the network, so an ordinary Enhance reads only what is on the phone.
        if (ShelfSlot.WORK in due) launch { readTermux(if (repoAsked) TermuxContext.ALL else TermuxContext.LOCAL, repoAsked) }
    }

    override fun toggle(slot: ShelfSlot) {
        if (shelfStore.has(slot) || slot in shelf.value.loading) {
            shelfStore.takeOff(slot)
            return
        }
        rule.reset()
        when (slot) {
            ShelfSlot.SCREENSHOT ->
                if (allowed(Manifest.permission.READ_MEDIA_IMAGES)) {
                    scope.launch { readScreenshot(ScreenshotReader.ASKED_MAX_AGE_MS, asked = true) }
                } else {
                    ContextPickerActivity.open(context, ContextPickerActivity.SCREENSHOTS)
                }
            ShelfSlot.WORK ->
                if (allowed(TERMUX_RUN_PERMISSION)) {
                    scope.launch { readTermux(TermuxContext.ALL, asked = true) }
                } else {
                    ContextPickerActivity.open(context, ContextPickerActivity.TERMUX)
                }
            ShelfSlot.FILE -> ContextPickerActivity.open(context, ContextPickerActivity.FILE)
        }
    }

    private suspend fun readScreenshot(maxAgeMs: Long, asked: Boolean) = read(ShelfSlot.SCREENSHOT) {
        val item = withTimeoutOrNull(SCREENSHOT_TIMEOUT_MS) { ScreenshotReader.latest(context, maxAgeMs) }
        if (item != null) shelfStore.put(ShelfSlot.SCREENSHOT, listOf(item))
        else shelfStore.failed(
            ShelfSlot.SCREENSHOT,
            if (asked) "No screenshot with readable text from the last day. Check that HORUS may see all photos." else null
        )
    }

    private suspend fun readTermux(kinds: List<String>, asked: Boolean) = read(ShelfSlot.WORK) {
        if (!allowed(TERMUX_RUN_PERMISSION)) {
            shelfStore.failed(ShelfSlot.WORK, TermuxContext.NEEDS_PERMISSION)
            return@read
        }
        when (val answer = TermuxContext.read(context, kinds, if (asked) ASKED_TERMUX_TIMEOUT_MS else AUTO_TERMUX_TIMEOUT_MS)) {
            is TermuxContext.Answer.Report -> shelfStore.put(
                ShelfSlot.WORK, answer.report.items, merge = true,
                message = answer.report.notes.joinToString(" ").ifEmpty { null }.takeIf { asked || answer.report.items.isEmpty() }
            )
            is TermuxContext.Answer.Problem -> shelfStore.failed(ShelfSlot.WORK, answer.message)
        }
    }

    private suspend fun read(slot: ShelfSlot, body: suspend () -> Unit) {
        shelfStore.loading(slot)
        try {
            body()
        } catch (cancelled: CancellationException) {
            shelfStore.failed(slot, null)
            throw cancelled
        } catch (err: Exception) {
            shelfStore.failed(slot, "${slot.label} couldn't be read: ${err.message ?: err.javaClass.simpleName}")
        }
    }

    private companion object {
        const val SCREENSHOT_TIMEOUT_MS = 6_000L
        const val AUTO_TERMUX_TIMEOUT_MS = 6_000L
        const val ASKED_TERMUX_TIMEOUT_MS = 35_000L
    }
}

/** The newest screenshot, turned into text on the phone. The picture itself goes nowhere. */
object ScreenshotReader {
    const val AUTO_MAX_AGE_MS = 10 * 60_000L
    const val ASKED_MAX_AGE_MS = 24 * 60 * 60_000L

    private data class Shot(val id: Long, val takenAtMs: Long)
    @Volatile private var lastRead: Pair<Long, String?>? = null

    suspend fun latest(context: Context, maxAgeMs: Long, nowMs: Long = System.currentTimeMillis()): ContextItem? {
        val shot = withContext(Dispatchers.IO) { newest(context, nowMs - maxAgeMs) } ?: return null
        val known = lastRead?.takeIf { it.first == shot.id }
        val text = if (known != null) known.second else {
            val uri = ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, shot.id)
            ImageText.read(context, uri)?.let(ContextText::cleanScreenshot).also { lastRead = shot.id to it }
        } ?: return null
        val age = EnhanceContext.ago((nowMs - shot.takenAtMs).coerceAtLeast(0))
        return ContextItem("shot-${shot.id}", "Screenshot, $age", text, ContextSource.SCREENSHOT)
    }

    fun forget() { lastRead = null }

    private fun newest(context: Context, sinceMs: Long): Shot? {
        val query = Bundle().apply {
            putString(
                ContentResolver.QUERY_ARG_SQL_SELECTION,
                "(${MediaStore.Images.Media.RELATIVE_PATH} LIKE ? OR ${MediaStore.Images.Media.DISPLAY_NAME} LIKE ?) " +
                    "AND ${MediaStore.Images.Media.DATE_ADDED} >= ?"
            )
            putStringArray(
                ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS,
                arrayOf("%Screenshots%", "Screenshot%", (sinceMs / 1000).toString())
            )
            putString(ContentResolver.QUERY_ARG_SQL_SORT_ORDER, "${MediaStore.Images.Media.DATE_ADDED} DESC")
            putInt(ContentResolver.QUERY_ARG_LIMIT, 1)
        }
        val columns = arrayOf(MediaStore.Images.Media._ID, MediaStore.Images.Media.DATE_ADDED)
        return context.contentResolver.query(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, columns, query, null)?.use {
            if (it.moveToFirst()) Shot(it.getLong(0), it.getLong(1) * 1000) else null
        }
    }
}

/** Text in a picture, recognised on the phone by ML Kit's bundled model. */
object ImageText {
    suspend fun read(context: Context, uri: Uri): String? {
        val image = withContext(Dispatchers.IO) { InputImage.fromFilePath(context, uri) }
        val recognizer = TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS)
        return try {
            suspendCancellableCoroutine { done ->
                recognizer.process(image)
                    .addOnSuccessListener { if (done.isActive) done.resume(it.text) }
                    .addOnFailureListener { if (done.isActive) done.resume(null) }
            }
        } finally {
            recognizer.close()
        }
    }
}

/** A file the operator picked, from the phone or from Google Drive's own picker entry. */
object PickedFile {
    private const val MAX_PDF_PAGES = 20
    private const val MAX_READ_CHARS = 200_000
    val TYPES = arrayOf(
        "text/*", "application/pdf", "application/json", "application/xml", "image/*",
        "application/vnd.google-apps.document", "application/vnd.google-apps.spreadsheet",
        "application/vnd.google-apps.presentation"
    )

    /** The item, or the reason there is none. */
    suspend fun read(context: Context, uri: Uri): Result<ContextItem> = runCatching {
        withContext(Dispatchers.IO) {
            val resolver = context.contentResolver
            val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
                if (it.moveToFirst()) it.getString(0) else null
            }.orEmpty().ifEmpty { "file" }
            val type = resolver.getType(uri).orEmpty()
            val raw = when {
                type.startsWith("application/vnd.google-apps") -> exported(context, uri)
                type == "application/pdf" -> pdfText(context) { resolver.openInputStream(uri) }
                type.startsWith("image/") -> ImageText.read(context, uri)
                else -> resolver.openInputStream(uri)?.bufferedReader()?.use(::firstPart)
            }
            val text = raw?.let { ContextText.clean(it) } ?: error("no readable text was found in $name")
            ContextItem("file", "File $name".take(80), text, ContextSource.FILE)
        }
    }

    /** Google Docs, Sheets and Slides have no bytes of their own; Drive hands them out in another format. */
    private fun exported(context: Context, uri: Uri): String? {
        val offered = context.contentResolver.getStreamTypes(uri, "*/*").orEmpty()
        val type = listOf("text/plain", "text/csv", "application/pdf").firstOrNull { it in offered }
            ?: error("Drive doesn't hand this file out as text or PDF. Download it as a PDF and pick that")
        fun stream() = context.contentResolver.openTypedAssetFileDescriptor(uri, type, null)?.createInputStream()
        return if (type == "application/pdf") pdfText(context) { stream() } else stream()?.bufferedReader()?.use(::firstPart)
    }

    private fun firstPart(reader: java.io.Reader): String {
        val buffer = CharArray(MAX_READ_CHARS)
        var n = 0
        while (n < buffer.size) {
            val got = reader.read(buffer, n, buffer.size - n)
            if (got < 0) break
            n += got
        }
        return String(buffer, 0, n)
    }

    private fun pdfText(context: Context, open: () -> java.io.InputStream?): String? {
        if (Build.VERSION.SDK_INT < 35) error("reading a PDF needs Android 15 or newer")
        // PdfRenderer needs a file it can jump around in, which Drive's stream isn't.
        val copy = File.createTempFile("picked", ".pdf", context.cacheDir)
        try {
            (open() ?: return null).use { from -> copy.outputStream().use { from.copyTo(it) } }
            ParcelFileDescriptor.open(copy, ParcelFileDescriptor.MODE_READ_ONLY).use { fd ->
                PdfRenderer(fd).use { pdf ->
                    val out = StringBuilder()
                    for (i in 0 until minOf(pdf.pageCount, MAX_PDF_PAGES)) {
                        pdf.openPage(i).use { page -> page.textContents.forEach { out.append(it.text).append('\n') } }
                        if (out.length > ContextText.MAX_CHARS * 2) break
                    }
                    return out.toString()
                }
            }
        } finally {
            copy.delete()
        }
    }
}

/** Runs keyboard_context.py in Termux, in the background, and waits for what it prints. */
object TermuxContext {
    val ALL = listOf("repo", "github", "recent", "memory")
    val LOCAL = listOf("repo", "recent")

    const val NEEDS_PERMISSION =
        "HORUS isn't allowed to run commands in Termux yet. Tap Repo & HORUS in the ✨ panel, or open the keyboard settings."
    private const val NO_ANSWER =
        "Termux didn't answer. Open Termux, and check that its settings file has allow-external-apps=true " +
            "(the keyboard settings have the command)."

    sealed class Answer {
        data class Report(val report: TermuxReport) : Answer()
        data class Problem(val message: String) : Answer()
    }

    /** Results are matched to the request that is waiting for them by a random id. */
    private val waiting = ConcurrentHashMap<String, CompletableDeferred<Bundle?>>()

    internal fun deliver(id: String, result: Bundle?) { waiting.remove(id)?.complete(result) }

    suspend fun read(context: Context, kinds: List<String>, timeoutMs: Long): Answer {
        val id = UUID.randomUUID().toString()
        val done = CompletableDeferred<Bundle?>()
        waiting[id] = done
        // One use, and only this app's own receiver can get it. Termux must be able to add the result.
        val callback = PendingIntent.getBroadcast(
            context, id.hashCode(), Intent(context, TermuxContextReceiver::class.java).setAction(id),
            PendingIntent.FLAG_ONE_SHOT or PendingIntent.FLAG_MUTABLE
        )
        try {
            val script = withContext(Dispatchers.IO) {
                context.assets.open("keyboard_context.py").bufferedReader().use { it.readText() }
            }
            start(context, command(script, kinds), callback)?.let { return Answer.Problem(it) }
            val result = withTimeoutOrNull(timeoutMs) { done.await() } ?: return Answer.Problem(NO_ANSWER)
            return explain(
                stdout = result.getString("stdout").orEmpty(),
                exitCode = result.getInt("exitCode", 0),
                error = result.getString("errmsg").orEmpty()
            )
        } finally {
            waiting.remove(id)
            callback.cancel()
        }
    }

    /**
     * Termux's bash hands the script to its Python as one argument, so nothing in it is read as
     * shell. A login shell is what puts HORUS's settings and Termux's programs in place.
     */
    internal fun command(script: String, kinds: List<String>): Array<String> =
        arrayOf("-lc", "command -v python3 >/dev/null || exit 127; exec python3 -I -c \"\$0\" \"\$@\"", script) + kinds

    internal fun explain(stdout: String, exitCode: Int, error: String): Answer {
        TermuxReport.parse(stdout)?.let { return Answer.Report(it) }
        return Answer.Problem(
            when {
                exitCode == 127 -> "Python isn't installed in Termux. Run pkg install python there, then try again."
                "allow-external-apps" in error -> NO_ANSWER
                error.isNotBlank() -> "Termux refused: ${error.trim().take(200)}"
                else -> "Termux ran the reader, but it stopped with code $exitCode."
            }
        )
    }

    private fun start(context: Context, args: Array<String>, callback: PendingIntent): String? {
        val intent = Intent("com.termux.RUN_COMMAND")
            .setComponent(ComponentName("com.termux", "com.termux.app.RunCommandService"))
            .putExtra("com.termux.RUN_COMMAND_PATH", "/data/data/com.termux/files/usr/bin/bash")
            .putExtra("com.termux.RUN_COMMAND_ARGUMENTS", args)
            .putExtra("com.termux.RUN_COMMAND_BACKGROUND", true)
            .putExtra("com.termux.RUN_COMMAND_COMMAND_LABEL", "HORUS keyboard: read the open repository")
            .putExtra("com.termux.RUN_COMMAND_PENDING_INTENT", callback)
        return try {
            val started = try {
                context.startService(intent)
            } catch (_: IllegalStateException) {
                context.startForegroundService(intent) // Termux isn't running; its service goes to the foreground itself.
            }
            if (started == null) "Termux isn't installed." else null
        } catch (_: SecurityException) {
            NEEDS_PERMISSION
        } catch (_: IllegalStateException) {
            "Open Termux once, then try again."
        }
    }
}

/** Not exported: only the one-use callback given to Termux reaches it. */
class TermuxContextReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) =
        TermuxContext.deliver(intent.action.orEmpty(), intent.getBundleExtra("result"))
}
