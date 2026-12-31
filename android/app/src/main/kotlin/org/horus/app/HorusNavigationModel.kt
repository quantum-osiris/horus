package org.horus.app

/** AnimatedContent can compose two screens at once. Only the intended screen may take the draft. */
internal class TabDraft(val target: HorusModeTab, val text: String) : java.io.Serializable {
    fun textFor(screen: HorusModeTab): String = if (screen == target) text else ""
}

/**
 * Every screen the app can show. Intents, the command palette and other screens name these, so the
 * ids stay stable. Pure Kotlin, JVM unit-testable.
 *
 * [switchLabel] is the screen's name in the small switch under the header when its place in the
 * navigation holds more than one screen.
 */
enum class HorusModeTab(
    val id: String,
    val label: String,
    val shortLabel: String,
    val switchLabel: String,
    val description: String,
) {
    WORKSTATION("workstation", "Fold Workstation", "Fold", "Editor", "Scratch editor, terminal and local AI tools"),
    TERMINAL("terminal", "Linux Terminal", "Term", "Terminal", "Full-height POSIX shell and the Termux launcher"),
    IDE("ide", "Antigravity IDE", "IDE", "Circuits", "DNA-Lang and OpenQASM 3 circuit editor and simulator"),
    WORKFORCE("workforce", "Workforce & EQD", "EQD", "EQD", "Roster, THOTH, release scorecard and Rule Lab"),
    BRIEF("brief", "Daily Brief", "Brief", "Brief", "Missions, backlog and node health"),
    INTELLIGENCE("intelligence", "Dual Intelligence", "Intel", "Compare", "Ask two local models and compare their answers"),
    DEVELOPER("developer", "HORUS Chat", "Chat", "Chat", "Chat with the HORUS session on your PC; missions, diffs and checkpoints"),
    PHONE("phone", "HORUS on this phone", "Phone", "On phone", "Chat with a model that runs on this phone and works offline"),
    RESEARCH("research", "Research Lab", "Lab", "Lab", "Sandboxed experiments and QEC benchmarks"),
    ISIS("isis", "ISIS Voice", "ISIS", "Voice", "Speak a request and route it"),
    SETTINGS("settings", "Workstation Setup", "Setup", "Setup", "Pairing, local models and the HORUS Keyboard");

    companion object {
        /**
         * A screen id, or a place id such as "missions" (the HORUS Keyboard's "→ Task" sends that one),
         * which opens the place's first screen. Anything else opens the editor.
         */
        fun fromId(raw: String?): HorusModeTab {
            val key = raw?.trim()
            return entries.firstOrNull { it.id.equals(key, ignoreCase = true) }
                ?: HorusDestination.entries.firstOrNull { it.id.equals(key, ignoreCase = true) }?.tabs?.first()
                ?: WORKSTATION
        }
    }
}

/**
 * The places in the rail (unfolded) and the bottom bar (folded), in the order of the work: Missions
 * first, because that is where HORUS on the PC is driven and checked; Code for quick edits on the
 * phone; then the quantum tools, EQD and the brief. Each screen belongs to exactly one place. A place
 * with several screens shows them as a small switch under the header. Setup is not in the rail or the
 * bar: the gear in the header opens it.
 */
enum class HorusDestination(
    val id: String,
    val label: String,
    val tabs: List<HorusModeTab>,
    val inNavigation: Boolean = true,
) {
    MISSIONS("missions", "Missions", listOf(HorusModeTab.DEVELOPER, HorusModeTab.PHONE, HorusModeTab.INTELLIGENCE, HorusModeTab.ISIS)),
    CODE("code", "Code", listOf(HorusModeTab.WORKSTATION, HorusModeTab.TERMINAL)),
    QUANTUM("quantum", "Quantum", listOf(HorusModeTab.IDE, HorusModeTab.RESEARCH)),
    EQD("eqd", "EQD", listOf(HorusModeTab.WORKFORCE)),
    BRIEF("brief", "Brief", listOf(HorusModeTab.BRIEF)),
    SETUP("setup", "Setup", listOf(HorusModeTab.SETTINGS), inNavigation = false);

    val hasSwitch: Boolean get() = tabs.size > 1

    /** The screen to open when this place is tapped: the last one visited here, else the first. */
    fun tabToOpen(lastVisited: HorusModeTab?): HorusModeTab =
        if (lastVisited != null && lastVisited in tabs) lastVisited else tabs.first()

    companion object {
        /** What the rail and the bottom bar show, in order. */
        val NAVIGATION: List<HorusDestination> = entries.filter { it.inNavigation }

        fun of(tab: HorusModeTab): HorusDestination = entries.first { tab in it.tabs }
    }
}
