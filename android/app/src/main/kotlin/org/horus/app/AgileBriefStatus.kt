package org.horus.app

import kotlinx.serialization.json.JsonObject
import org.osiris.android.sdk.arr
import org.osiris.android.sdk.bool
import org.osiris.android.sdk.int
import org.osiris.android.sdk.obj
import org.osiris.android.sdk.str

/** Shared wording for the brief, home screen, ambient display and spoken summaries. */
internal data class AgileBriefStatus(
    val metric: String,
    val summary: String,
    val focus: String,
    val proposals: List<JsonObject> = emptyList(),
)

internal fun agileBriefStatus(card: JsonObject): AgileBriefStatus {
    val total = card.int("total_count", -1)
    val done = card.int("done_count", -1)
    val observed = card.int("observed_count", -1)
    val unknown = card.int("unknown_count", -1)
    // Cached older briefs used unrelated TASKS.md counts. Never reuse them as story evidence.
    if (!card.bool("available") || card.str("authority") != "NONE" ||
        total <= 0 || observed !in 0..total || unknown != total - observed || done !in 0..observed
    ) {
        return AgileBriefStatus("—", "Backlog evidence unavailable", "Refresh the brief to check progress")
    }
    val (metric, summary) = when {
        observed == 0 -> "Unknown" to "Progress unknown for all $total stories"
        unknown > 0 -> "Partial" to "$done of $total stories recorded, $unknown unknown"
        else -> "$done/$total" to "$done of $total stories recorded"
    }
    val focus = card.obj("focus")
    val id = focus.str("id")
    val signal = focus.str("signal")
    val busy = card.bool("observed_busy")
    val label = when {
        signal == "RECONCILE" -> "Reconcile $id"
        signal == "RESUME" -> "Check active work on $id"
        busy -> "Work in progress"
        signal == "REVIEW" -> "Review $id"
        signal == "REPAIR" -> "Repair $id"
        signal == "INSPECT" -> "Inspect $id"
        signal == "PROPOSE" && observed > 0 -> "Proposal $id"
        else -> "No proposal selected"
    }
    val proposals = if (busy || observed == 0 || signal == "RECONCILE" || signal == "RESUME") {
        emptyList()
    } else {
        card.arr("ready_stories").filter { it.str("signal") == "PROPOSE" }
    }
    return AgileBriefStatus(metric, summary, label, proposals)
}
