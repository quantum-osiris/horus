package org.horus.app

/**
 * The words and layout choices of the Missions place's first screen. Pure Kotlin, JVM unit-testable.
 *
 * The screen opens on Chat: the HORUS session on the PC, a composer and Send. Checkpoint, the diff
 * and saving a reply as a mission are a tap away in the chat's menu instead of buttons around the
 * composer, and the session list's filter sits in the list, not in the top row.
 */
enum class MissionsPane(val label: String) {
    CHAT("Chat"),
    MISSIONS("Missions"),
    FILES("Files"),
}

enum class ChatMenuAction(val label: String) {
    CHECKPOINT("Checkpoint"),
    DIFF("Show diff"),
    SAVE_AS_MISSION("Save as mission"),
}

object MissionsChatModel {
    fun paneLabel(pane: MissionsPane, missionCount: Int): String =
        if (pane == MissionsPane.MISSIONS) "${pane.label} ($missionCount)" else pane.label

    /** The chat's one mode switch: read-only questions, or a task that edits files and verifies them. */
    fun modeLabel(editTask: Boolean): String = if (editTask) "Edit task" else "Chat · read-only"
}
