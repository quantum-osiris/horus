package org.horus.app

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.widget.RemoteViews
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import kotlinx.serialization.json.JsonObject
import org.osiris.android.sdk.arr
import org.osiris.android.sdk.int
import org.osiris.android.sdk.obj
import org.osiris.android.sdk.str

/**
 * Home-screen and Lock-screen widget displaying the deterministic HORUS Daily Brief summary
 * and 1-tap launch targets for Brief, New Mission, and ISIS Voice.
 */
class HorusBriefWidgetProvider : AppWidgetProvider() {

    override fun onUpdate(context: Context, appWidgetManager: AppWidgetManager, appWidgetIds: IntArray) {
        updateAllWidgets(context, appWidgetManager, appWidgetIds)
    }

    override fun onReceive(context: Context, intent: Intent) {
        super.onReceive(context, intent)
        if (intent.action == ACTION_REFRESH_WIDGET) {
            refreshAll(context)
        }
    }

    companion object {
        const val ACTION_REFRESH_WIDGET = "org.horus.app.ACTION_REFRESH_WIDGET"

        fun refreshAll(context: Context) {
            val mgr = AppWidgetManager.getInstance(context)
            val ids = mgr.getAppWidgetIds(ComponentName(context, HorusBriefWidgetProvider::class.java))
            if (ids.isNotEmpty()) {
                updateAllWidgets(context, mgr, ids)
            }
        }

        private fun updateAllWidgets(context: Context, mgr: AppWidgetManager, ids: IntArray) {
            val prefs = HorusPreferences(context)
            val brief = prefs.loadCachedBrief().first
            val redact = prefs.ambientPrivacyRedact
            val cards = brief?.obj("cards") ?: JsonObject(emptyMap())
            val missions = cards.obj("missions").arr("items")
            val agile = cards.obj("agile_backlog")
            val modelsCount = cards.obj("local_models").int("count")
            val period = brief?.str("period")?.uppercase()?.ifBlank { "DAILY" } ?: "DAILY"

            val headline = when {
                redact -> "${missions.size} tracked missions • Privacy mode enabled"
                missions.isNotEmpty() -> "Mission: ${missions.first().str("title")}"
                agile.arr("ready_stories").isNotEmpty() -> {
                    val s = agile.arr("ready_stories").first()
                    "Next gate: ${s.str("id")} — ${s.str("title")}"
                }
                else -> "HORUS ready • Tap to inspect missions & local intelligence"
            }
            val metrics = "Sprint ${agile.int("done_count")}/${agile.int("total_count")} • ${missions.size} missions • $modelsCount local models"
            val badge = when (prefs.routingMode.name) {
                "NODE_ALPHA_LOCAL_ONLY" -> "α Local"
                "NODE_BETA_WORKSTATION" -> "β PC"
                else -> "α • β Auto"
            }

            for (id in ids) {
                val views = RemoteViews(context.packageName, R.layout.widget_horus_brief)
                views.setTextViewText(R.id.widget_title, "HORUS $period BRIEF")
                views.setTextViewText(R.id.widget_node_badge, badge)
                views.setTextViewText(R.id.widget_headline, headline)
                views.setTextViewText(R.id.widget_metrics, metrics)

                views.setOnClickPendingIntent(R.id.widget_root, tabPendingIntent(context, "brief", 101))
                views.setOnClickPendingIntent(R.id.widget_btn_brief, tabPendingIntent(context, "brief", 102))
                views.setOnClickPendingIntent(R.id.widget_btn_task, tabPendingIntent(context, "developer", 103))
                views.setOnClickPendingIntent(R.id.widget_btn_isis, tabPendingIntent(context, "isis", 104))
                mgr.updateAppWidget(id, views)
            }
        }

        private fun tabPendingIntent(context: Context, tab: String, reqCode: Int): PendingIntent {
            val intent = Intent("org.horus.app.ACTION_INGEST").apply {
                setPackage(context.packageName)
                putExtra("horus_target_tab", tab)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            }
            return PendingIntent.getActivity(
                context,
                reqCode,
                intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
        }
    }
}

/**
 * Android Quick Settings Tile giving 1-tap entry to HORUS Daily Brief and routing status.
 */
class HorusQuickTileService : TileService() {

    override fun onStartListening() {
        super.onStartListening()
        val tile = qsTile ?: return
        val prefs = HorusPreferences(applicationContext)
        val brief = prefs.loadCachedBrief().first
        val missionCount = brief?.obj("cards")?.obj("missions")?.arr("items")?.size ?: 0
        tile.state = Tile.STATE_ACTIVE
        tile.label = "HORUS"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            tile.subtitle = if (missionCount > 0) "$missionCount missions" else prefs.routingMode.name.lowercase()
        }
        tile.updateTile()
    }

    override fun onClick() {
        super.onClick()
        val intent = Intent("org.horus.app.ACTION_INGEST").apply {
            setPackage(packageName)
            putExtra("horus_target_tab", "brief")
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        }
        if (Build.VERSION.SDK_INT >= 34) {
            val pi = PendingIntent.getActivity(
                this,
                201,
                intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            startActivityAndCollapse(pi)
        } else {
            @Suppress("DEPRECATION")
            startActivityAndCollapse(intent)
        }
    }
}

/**
 * Optional low-priority ongoing status notification so active HORUS missions and pending approvals
 * surface on the Android Lock Screen and Samsung One UI live status surfaces without root.
 */
object HorusLiveMissionNotifier {
    private const val CHANNEL_ID = "horus_live_missions"
    private const val NOTIFICATION_ID = 8775

    fun syncFromBrief(context: Context, brief: JsonObject) {
        val prefs = HorusPreferences(context)
        val mgr = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (!prefs.liveMissionNotification) {
            mgr.cancel(NOTIFICATION_ID)
            return
        }
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }

        val channel = NotificationChannel(
            CHANNEL_ID,
            "HORUS Active Missions",
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = "Displays active HORUS engineering missions and pending approvals."
            setShowBadge(false)
        }
        mgr.createNotificationChannel(channel)

        val cards = brief.obj("cards")
        val missions = cards.obj("missions").arr("items")
        val pending = cards.obj("pending_decisions").int("total_pending")
        if (missions.isEmpty() && pending == 0) {
            mgr.cancel(NOTIFICATION_ID)
            return
        }

        val leadTitle = if (prefs.ambientPrivacyRedact) {
            "${missions.size} HORUS mission(s) active"
        } else {
            missions.firstOrNull()?.str("title")?.ifBlank { "HORUS Mission Active" } ?: "HORUS Operator Decision Pending"
        }
        val body = buildString {
            append("${missions.size} mission(s)")
            if (pending > 0) append(" • $pending pending decision(s)")
            append(" • Local Ollama")
        }
        val openIntent = Intent("org.horus.app.ACTION_INGEST").apply {
            setPackage(context.packageName)
            putExtra("horus_target_tab", "developer")
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        }
        val pi = PendingIntent.getActivity(
            context,
            301,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val notification = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(leadTitle)
            .setContentText(body)
            .setContentIntent(pi)
            .setOngoing(missions.any { it.str("status") in setOf("running", "in_progress", "queued") })
            .setOnlyAlertOnce(true)
            .setVisibility(
                if (prefs.ambientPrivacyRedact) NotificationCompat.VISIBILITY_PRIVATE else NotificationCompat.VISIBILITY_PUBLIC
            )
            .build()
        mgr.notify(NOTIFICATION_ID, notification)
    }
}
