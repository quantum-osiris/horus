package org.horus.app

import java.io.IOException
import kotlinx.serialization.json.JsonObject
import org.osiris.android.sdk.HorusApiException
import org.osiris.android.sdk.bool
import org.osiris.android.sdk.str

/** What a notice reports. SUCCESS (green) is kept for independently verified results. */
enum class NoticeTone { INFO, SUCCESS, WARNING, ERROR }

/** One status line under a session transcript: the plain cause first, the raw detail after it. */
data class SessionNotice(
    val tone: NoticeTone,
    val text: String,
    val detail: String = "",
    val repeats: Int = 1,
) {
    /** The text with a repeat count, such as "Lost contact with the workstation · retrying ×3". */
    val display: String get() = if (repeats > 1) "$text ×$repeats" else text
}

/**
 * Tone for a `verification.completed` payload. It applies the rule the terminal's state store uses
 * (src/horus/tui/state/store.py): green only for VERIFIED_SUCCESS with an accepted QCA verdict, passing
 * deterministic checks and a receipt; INTERNAL_CHECKS_PASSED and INDEPENDENT_VERIFICATION_PENDING are amber;
 * anything else is red.
 */
fun verificationTone(payload: JsonObject, evidenceId: String = ""): NoticeTone {
    val outcome = payload.str("outcome")
    val receipt = evidenceId.ifBlank { payload.str("verification_receipt_id") }
    return when {
        outcome == "INTERNAL_CHECKS_PASSED" || outcome == "INDEPENDENT_VERIFICATION_PENDING" -> NoticeTone.WARNING
        outcome == "VERIFIED_SUCCESS" &&
            payload.str("qca_verdict") == "accepted" &&
            payload.bool("deterministic_all_passed") &&
            receipt.isNotBlank() -> NoticeTone.SUCCESS
        else -> NoticeTone.ERROR
    }
}

private val COLLAPSIBLE = setOf(TranscriptLine.Who.ERROR, TranscriptLine.Who.NOTE)

/**
 * Adds [incoming] to [lines]. An error or note identical to the line just before it raises that line's
 * count instead of adding another copy, so one repeated failure shows as one banner.
 */
fun appendTranscriptLines(lines: MutableList<TranscriptLine>, incoming: List<TranscriptLine>) {
    for (line in incoming) {
        val last = lines.lastOrNull()
        if (last != null && line.who in COLLAPSIBLE && last.who == line.who && last.code == line.code && last.text == line.text) {
            lines[lines.lastIndex] = last.copy(repeats = last.repeats + 1, needsCheckpoint = line.needsCheckpoint)
        } else {
            lines.add(line)
        }
    }
}

private fun apiDetail(e: HorusApiException): String =
    if (e.code == "HTTP_${e.status}") "HTTP ${e.status}" else "${e.code} · HTTP ${e.status}"

/**
 * Notice for a failed poll of a session's events. The caller retries; the same failure again raises the
 * count. A refusal from HORUS is red, a lost connection amber, and the raw message stays as the detail.
 */
fun eventsPollNotice(error: Throwable, previous: SessionNotice?): SessionNotice {
    val raw = error.message?.trim().orEmpty()
    val next = when (error) {
        is HorusApiException -> SessionNotice(
            tone = NoticeTone.ERROR,
            text = "${raw.ifBlank { "HORUS refused the request" }} · retrying",
            detail = apiDetail(error),
        )
        is IOException -> SessionNotice(
            tone = NoticeTone.WARNING,
            text = "Lost contact with the workstation · retrying",
            detail = raw.ifBlank { error.javaClass.simpleName },
        )
        else -> SessionNotice(
            tone = NoticeTone.WARNING,
            text = "Session updates failed · retrying",
            detail = raw.ifBlank { error.javaClass.simpleName },
        )
    }
    return if (previous != null && previous.copy(repeats = 1) == next) previous.copy(repeats = previous.repeats + 1) else next
}

/** Notice for an operator action (send, checkpoint, resume, diff) that failed. */
fun actionFailedNotice(error: Throwable): SessionNotice {
    val raw = error.message?.trim().orEmpty()
    return when (error) {
        is HorusApiException -> SessionNotice(NoticeTone.ERROR, raw.ifBlank { "HORUS refused the request" }, apiDetail(error))
        else -> SessionNotice(NoticeTone.ERROR, raw.ifBlank { error.javaClass.simpleName })
    }
}
