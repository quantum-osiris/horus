package org.horus.app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.BatteryManager
import android.os.Handler
import android.os.Looper
import android.service.dreams.DreamService
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import kotlinx.serialization.json.JsonObject
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.arr
import org.osiris.android.sdk.bool
import org.osiris.android.sdk.int
import org.osiris.android.sdk.obj
import org.osiris.android.sdk.str
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * HORUS Ambient Intelligence Screen Saver (Android DreamService).
 *
 * Appears natively in Android / Samsung Settings -> Display -> Screen saver.
 * Uses pure OLED black (#000000), dimmed rendering (`isScreenBright = false`),
 * 60-second pixel shifting for burn-in protection, privacy redaction mode, and
 * deterministic telemetry polling (never running LLM inference to refresh the clock).
 */
class HorusAmbientDreamService : DreamService() {

    private val mainHandler = Handler(Looper.getMainLooper())
    private val ioExecutor = Executors.newSingleThreadExecutor()
    private lateinit var coordinator: HorusWorkstationCoordinator

    private lateinit var shiftContainer: LinearLayout
    private lateinit var clockView: TextView
    private lateinit var dateBatteryView: TextView
    private lateinit var nodesModelsView: TextView
    private lateinit var missionsSprintView: TextView
    private lateinit var workforceApprovalsView: TextView
    private lateinit var researchPrioritiesView: TextView

    private var tickStep = 0
    private var batteryPct = -1
    private var isCharging = false
    private var receiverRegistered = false

    private val systemReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            when (intent?.action) {
                Intent.ACTION_BATTERY_CHANGED -> {
                    val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
                    val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, 100).coerceAtLeast(1)
                    batteryPct = ((level * 100f) / scale).roundToInt()
                    val status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
                    isCharging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
                        status == BatteryManager.BATTERY_STATUS_FULL
                    updateClockAndHeader()
                }
                Intent.ACTION_TIME_TICK, Intent.ACTION_TIME_CHANGED -> {
                    applyPixelShift()
                    updateClockAndHeader()
                }
            }
        }
    }

    private val telemetryPollRunnable = object : Runnable {
        override fun run() {
            refreshAmbientTelemetryAsync()
            mainHandler.postDelayed(this, 60_000L)
        }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        isInteractive = true
        isFullscreen = true
        isScreenBright = false
        coordinator = HorusWorkstationCoordinator(applicationContext)
        setContentView(buildAmbientRoot())
    }

    override fun onDreamingStarted() {
        super.onDreamingStarted()
        val filter = IntentFilter().apply {
            addAction(Intent.ACTION_TIME_TICK)
            addAction(Intent.ACTION_TIME_CHANGED)
            addAction(Intent.ACTION_BATTERY_CHANGED)
        }
        registerReceiver(systemReceiver, filter)
        receiverRegistered = true
        updateClockAndHeader()
        coordinator.prefs.loadCachedBrief().first?.let { renderBriefTelemetry(it, null) }
        mainHandler.post(telemetryPollRunnable)
    }

    override fun onDreamingStopped() {
        mainHandler.removeCallbacks(telemetryPollRunnable)
        if (receiverRegistered) {
            runCatching { unregisterReceiver(systemReceiver) }
            receiverRegistered = false
        }
        super.onDreamingStopped()
    }

    override fun onDetachedFromWindow() {
        ioExecutor.shutdownNow()
        super.onDetachedFromWindow()
    }

    private fun buildAmbientRoot(): View {
        val root = FrameLayout(this).apply {
            setBackgroundColor(Color.BLACK)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        shiftContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(32), dp(28), dp(32), dp(28))
            layoutParams = FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.CENTER,
            )
        }

        val brand = TextView(this).apply {
            text = "HORUS AMBIENT WORKSTATION"
            setTextColor(Color.parseColor("#38BDF8"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            typeface = Typeface.MONOSPACE
            letterSpacing = 0.14f
        }
        shiftContainer.addView(brand)

        clockView = TextView(this).apply {
            text = "00:00"
            setTextColor(Color.parseColor("#E6EDF3"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 56f)
            typeface = Typeface.create("sans-serif-light", Typeface.NORMAL)
        }
        shiftContainer.addView(clockView)

        dateBatteryView = TextView(this).apply {
            setTextColor(Color.parseColor("#8B949E"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setPadding(0, 0, 0, dp(16))
        }
        shiftContainer.addView(dateBatteryView)

        nodesModelsView = createCardLine("#34D399")
        missionsSprintView = createCardLine("#E6EDF3")
        workforceApprovalsView = createCardLine("#C9D1D9")
        researchPrioritiesView = createCardLine("#A78BFA")

        shiftContainer.addView(nodesModelsView)
        shiftContainer.addView(missionsSprintView)
        shiftContainer.addView(workforceApprovalsView)
        shiftContainer.addView(researchPrioritiesView)

        val actionsRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(16), 0, 0)
        }
        actionsRow.addView(actionPill("Open Daily Brief", "#38BDF8") { openTabAndWake("brief") })
        actionsRow.addView(actionPill("ISIS Voice", "#A78BFA") { openTabAndWake("isis") })
        actionsRow.addView(actionPill("Dismiss", "#8B949E") { finish() })
        shiftContainer.addView(actionsRow)

        root.addView(shiftContainer)
        return root
    }

    private fun createCardLine(textColorHex: String): TextView = TextView(this).apply {
        setTextColor(Color.parseColor(textColorHex))
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
        maxLines = 2
        ellipsize = TextUtils.TruncateAt.END
        background = GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = dp(10).toFloat()
            setColor(Color.parseColor("#080B10"))
            setStroke(1, Color.parseColor("#1B222C"))
        }
        setPadding(dp(14), dp(10), dp(14), dp(10))
        val lp = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        )
        lp.bottomMargin = dp(8)
        layoutParams = lp
    }

    private fun actionPill(label: String, strokeHex: String, onTap: () -> Unit): TextView =
        TextView(this).apply {
            text = label
            setTextColor(Color.parseColor(strokeHex))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(18).toFloat()
                setColor(Color.parseColor("#0A0E14"))
                setStroke(1, Color.parseColor(strokeHex))
            }
            setPadding(dp(14), dp(8), dp(14), dp(8))
            val lp = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
            lp.rightMargin = dp(10)
            layoutParams = lp
            setOnClickListener { onTap() }
        }

    private fun updateClockAndHeader() {
        val now = Date()
        clockView.text = SimpleDateFormat("HH:mm", Locale.US).format(now)
        val dateText = SimpleDateFormat("EEE, MMM d", Locale.US).format(now)
        val battText = if (batteryPct >= 0) {
            val state = if (isCharging) "Charging" else "Battery"
            " • $state $batteryPct%"
        } else ""
        dateBatteryView.text = "$dateText$battText"
    }

    private fun applyPixelShift() {
        tickStep = (tickStep + 1) % 360
        val rad = Math.toRadians((tickStep * 17).toDouble())
        val maxShift = dp(14).toFloat()
        shiftContainer.translationX = (sin(rad) * maxShift).toFloat()
        shiftContainer.translationY = (cos(rad * 0.7) * maxShift).toFloat()
    }

    private fun refreshAmbientTelemetryAsync() {
        ioExecutor.execute {
            val snap = runCatching {
                coordinator.probeConnectivity(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
            }.getOrNull()
            val freshBrief = runCatching {
                val (sdk, _) = coordinator.sdkFor(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
                sdk?.dailyBrief()?.also { coordinator.prefs.cacheBriefSnapshot(it.toString()) }
            }.getOrNull()
            val brief = freshBrief ?: coordinator.prefs.loadCachedBrief().first
            mainHandler.post { renderBriefTelemetry(brief, snap) }
        }
    }

    private fun renderBriefTelemetry(brief: JsonObject?, snap: NodeConnectivitySnapshot?) {
        val redact = coordinator.prefs.ambientPrivacyRedact
        val cards = brief?.obj("cards") ?: JsonObject(emptyMap())
        val nodeHealth = cards.obj("node_health")
        val models = cards.obj("local_models")
        val missions = cards.obj("missions").arr("items")
        val agile = cards.obj("agile_backlog")
        val workforce = cards.obj("workforce")
        val decisions = cards.obj("pending_decisions")
        val quantum = cards.obj("quantum_research")
        val priorities = cards.obj("daily_priorities").arr("items")

        val betaUp = snap?.betaOnline ?: (nodeHealth.str("status") == "online")
        val alphaUp = snap?.alphaOllamaOnline ?: false
        val modelCount = models.int("count").coerceAtLeast(snap?.alphaOllamaModels?.size ?: 0)
        val memFree = nodeHealth.str("mem_available_mb")
        nodesModelsView.text = buildString {
            append("Node Beta: ${if (betaUp) "ONLINE" else "standby"}")
            append(" • Node Alpha: ${if (alphaUp) "Ollama ready" else "mobile"}")
            append(" • Local models: $modelCount")
            if (memFree.isNotBlank()) append(" • Free RAM: ${memFree}MB")
        }

        val topStory = agile.arr("ready_stories").firstOrNull()
        missionsSprintView.text = if (redact) {
            "Missions: ${missions.size} tracked • Sprint: ${agile.int("done_count")}/${agile.int("total_count")} complete (Privacy redacted)"
        } else {
            val leadMission = missions.firstOrNull()?.str("title")?.ifBlank { null } ?: "No active mission"
            val storyTag = topStory?.let { "${it.str("id")} (${it.str("title").take(28)})" } ?: "All gates clear"
            "Mission: $leadMission\nSprint: ${agile.int("done_count")}/${agile.int("total_count")} • Next: $storyTag"
        }

        val pendingTotal = decisions.int("total_pending")
        workforceApprovalsView.text =
            "Workforce: ${workforce.int("agent_count")} agents (${workforce.int("running_count")} active, ${workforce.int("completed_count")} done) • Pending approvals: $pendingTotal"

        val latestExp = quantum.arr("recent_experiments").firstOrNull()
        val expSummary = latestExp?.let {
            "${it.str("circuit").ifBlank { "circuit" }} (${if (it.bool("ok", true)) "VERIFIED" else "CHECK"})"
        } ?: "Ready (CLASSICAL_SIMULATION)"
        val topPriority = if (redact) {
            "${priorities.size} scheduled items"
        } else {
            priorities.firstOrNull { !it.bool("done") }?.str("title") ?: "All daily priorities clear"
        }
        researchPrioritiesView.text = "Quantum Lab: $expSummary\nObjective: $topPriority"
    }

    private fun openTabAndWake(tab: String) {
        val intent = Intent("org.horus.app.ACTION_INGEST").apply {
            setPackage(packageName)
            putExtra("horus_target_tab", tab)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        }
        runCatching { startActivity(intent) }
        finish()
    }

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).roundToInt()
}
