package org.horus.app

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.edit
import java.util.UUID
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

internal const val TERMUX_PERMISSION = "com.termux.permission.RUN_COMMAND"
internal val labPreviewBuild get() = BuildConfig.APPLICATION_ID == "org.horus.app.lab"

/** One phone build at a time, independent of the lifetime of the Settings composable. */
internal object AndroidUpdates {
    val main = MainRevisionCheck(BuildConfig.HORUS_REVISION)
    var state by mutableStateOf(AndroidUpdateState())
        private set
    private var loaded = false
    private val handler = Handler(Looper.getMainLooper())
    private var expiry: Runnable? = null
    private val progress = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val next = state.progress(intent.action, intent.getStringExtra("event").orEmpty())
            if (next != state) save(context.applicationContext, next)
        }
    }

    private fun prefs(context: Context) = context.getSharedPreferences("horus_app_update", Context.MODE_PRIVATE)

    fun restore(context: Context) {
        if (loaded) return
        loaded = true
        val saved = prefs(context).getString("state", null) ?: return
        val restored = runCatching { Json.decodeFromString<AndroidUpdateState>(saved) }.getOrNull() ?: return
        val installed = context.packageManager.getPackageInfo(context.packageName, PackageManager.PackageInfoFlags.of(0))
        if (installed.lastUpdateTime > restored.startedAt) return
        save(context.applicationContext, restored)
    }

    fun start(context: Context) {
        // A Lab installation must never fall back to a phone build of the stable package.
        if (labPreviewBuild && !githubBuild) return
        restore(context)
        if (state.running) return
        val app = context.applicationContext
        val release = main.state.release
        if (githubBuild && release == null) {
            save(app, AndroidUpdateState().failure("Check GitHub again before updating."))
            return
        }
        val run = AndroidUpdateState(
            id = UUID.randomUUID().toString().replace("-", ""),
            startedAt = System.currentTimeMillis(),
            stage = UpdateStage.STARTING,
            revision = release?.revision.orEmpty(),
            releaseDigest = release?.digest.orEmpty(),
            syncOnly = release?.revision == BuildConfig.HORUS_REVISION,
        )
        save(app, run)
        // The explicit, private receiver needs a mutable PendingIntent for Termux's result bundle.
        val callback = PendingIntent.getBroadcast(
            app, 0, Intent(app, AndroidUpdateResultReceiver::class.java).setAction(run.resultAction),
            PendingIntent.FLAG_ONE_SHOT or PendingIntent.FLAG_MUTABLE,
        )
        launchTermuxUpdate(context, run.id, callback, release, run.syncOnly)?.let { error ->
            callback.cancel()
            save(app, run.failure(error))
        }
    }

    fun finish(context: Context, intent: Intent) {
        restore(context)
        val result = intent.getBundleExtra("result")
        val next = state.result(
            intent.action,
            result?.getInt("err", 0),
            result?.getInt("exitCode", Int.MIN_VALUE)?.takeUnless { it == Int.MIN_VALUE },
        )
        if (next != state) save(context.applicationContext, next)
    }

    private fun save(app: Context, next: AndroidUpdateState) {
        if (!state.running && next.running) {
            // Termux runs under a different UID. Listen only for this build's random, package-scoped action.
            app.registerReceiver(progress, IntentFilter(next.progressAction), Context.RECEIVER_EXPORTED)
        } else if (state.running && !next.running) {
            app.unregisterReceiver(progress)
        }
        state = next
        prefs(app).edit { putString("state", Json.encodeToString(next)) }
        expiry?.let(handler::removeCallbacks)
        expiry = null
        if (next.running) {
            val remaining = (next.startedAt + next.timeoutMs - System.currentTimeMillis()).coerceIn(0L, next.timeoutMs)
            val timeout = Runnable {
                if (state.running && state.id == next.id) {
                    save(app, state.failure("No completion report. Check the Termux session before retrying."))
                }
            }
            expiry = timeout
            handler.postDelayed(timeout, remaining)
        }
    }
}

class AndroidUpdateResultReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = AndroidUpdates.finish(context, intent)
}
