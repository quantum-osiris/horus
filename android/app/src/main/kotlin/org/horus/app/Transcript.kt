package org.horus.app

import org.json.JSONObject

data class Line(val who: Who, val text: String) {
    enum class Who { YOU, HORUS, TOOL, NOTE, ERROR }
}

/** What one journal event says on screen, or null for events that are only bookkeeping. */
fun lineFor(event: JSONObject): Line? {
    val p = event.optJSONObject("payload") ?: JSONObject()
    return when (event.optString("event_type")) {
        "message.submitted" -> Line(Line.Who.YOU, p.optString("text"))
        "stream.completed" -> Line(Line.Who.HORUS, p.optString("content"))
        "tool.completed" -> Line(
            Line.Who.TOOL,
            (if (p.optBoolean("ok")) "✓ " else "✗ ") + p.optString("tool_name") + "  " + p.optString("summary"),
        )
        "verification.completed" -> Line(
            Line.Who.NOTE,
            "Checks: " + p.optString("qca_verdict") + "  " + p.optString("verification_note"),
        )
        "auth.requested" -> Line(Line.Who.NOTE, "Waiting for approval at the workstation console.")
        "execution.cancelled" -> Line(Line.Who.NOTE, "Cancelled.")
        "error.structured" -> Line(Line.Who.ERROR, p.optString("message"))
        else -> null
    }
}
