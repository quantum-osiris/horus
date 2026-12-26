package org.horus.app

import kotlinx.serialization.json.JsonObject
import org.osiris.android.sdk.bool
import org.osiris.android.sdk.obj
import org.osiris.android.sdk.str

data class TranscriptLine(
    val who: Who,
    val text: String,
    val code: String = "",
    val needsCheckpoint: Boolean = false,
    /** Colour for a VERIFY line, from [verificationTone]. Other kinds keep their own colour. */
    val tone: NoticeTone = NoticeTone.INFO,
    /** How many identical consecutive events this line stands for (see [appendTranscriptLines]). */
    val repeats: Int = 1,
) {
    enum class Who { YOU, HORUS, TOOL, VERIFY, NOTE, ERROR }
}

/** Formats a single HORUS session journal event for display in Developer & Intelligence views. */
fun transcriptLineFor(event: JsonObject): TranscriptLine? {
    val p = event.obj("payload")
    return when (event.str("event_type")) {
        "message.submitted" -> TranscriptLine(TranscriptLine.Who.YOU, p.str("text"))
        "stream.completed" -> TranscriptLine(TranscriptLine.Who.HORUS, p.str("content"))
        "tool.completed" -> TranscriptLine(
            who = TranscriptLine.Who.TOOL,
            text = (if (p.bool("ok")) "✓ " else "✗ ") + p.str("tool_name") + "  " + p.str("summary"),
        )
        "verification.completed" -> {
            val verdict = p.str("qca_verdict").ifBlank { p.str("outcome").ifBlank { "unknown" } }
            val note = p.str("verification_note")
            TranscriptLine(
                who = TranscriptLine.Who.VERIFY,
                text = "Verification: $verdict" + if (note.isBlank()) "" else " — $note",
                tone = verificationTone(p, event.str("evidence_id")),
            )
        }
        "session.checkpointed" -> TranscriptLine(
            who = TranscriptLine.Who.NOTE,
            text = "Checkpoint recorded (${p.str("head_commit").take(10).ifBlank { "workspace synced" }}).",
        )
        "auth.requested" -> TranscriptLine(
            who = TranscriptLine.Who.NOTE,
            text = "Awaiting operator confirmation at the workstation console.",
        )
        "execution.cancelled" -> TranscriptLine(TranscriptLine.Who.NOTE, "Execution cancelled.")
        "error.structured" -> {
            val msg = p.str("message")
            val code = p.str("code")
            val checkpointHint = "/checkpoint" in msg || code == "WORKSPACE_DRIFT" || "changed outside session" in msg
            TranscriptLine(
                who = TranscriptLine.Who.ERROR,
                text = msg,
                code = code,
                needsCheckpoint = checkpointHint,
            )
        }
        else -> null
    }
}
