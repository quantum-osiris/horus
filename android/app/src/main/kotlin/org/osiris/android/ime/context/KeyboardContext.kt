package org.osiris.android.ime.context

/**
 * Phase-3 context classification: terminal/code hosts get a literal shell
 * snippet strip; everything else gets the AOSP lexicon completion bar.
 * Pure Kotlin — JVM unit-testable.
 */
enum class KeyboardContextKind {
    PROSE,
    TERMINAL
}

object KeyboardContextClassifier {

    const val TERMUX_PACKAGE = "com.termux"

    fun classify(targetPackage: String?, devDeckToggle: Boolean = false): KeyboardContextKind {
        val pkg = targetPackage?.trim().orEmpty()
        return if (pkg == TERMUX_PACKAGE || devDeckToggle) {
            KeyboardContextKind.TERMINAL
        } else {
            KeyboardContextKind.PROSE
        }
    }

    /**
     * Phase-3.3 compact 1-row shell snippet strip for terminal contexts.
     * Inserted via commitText() WITHOUT any trailing newline.
     */
    val TERMINAL_SNIPPETS: List<String> = listOf(
        "pytest -q",
        "git status",
        "git diff",
        "horus ",
        ".venv/bin/python -m ",
        "cd ",
        "| grep ",
        "--help",
        "127.0.0.1:"
    )
}

/**
 * When the completion bar may read the text before the cursor.
 *
 * Reading is allowed only while the AOSP completion bar is actually shown:
 * never in a sensitive-bypass field (passwords, OTP, PIN, manual shield),
 * never in terminal contexts (they show shell snippets, not completions) and
 * never while the tool drawer is hidden.
 */
object CompletionReadPolicy {
    fun mayReadTextBeforeCursor(
        sensitiveBypass: Boolean,
        contextKind: KeyboardContextKind,
        completionBarVisible: Boolean
    ): Boolean = !sensitiveBypass &&
        contextKind == KeyboardContextKind.PROSE &&
        completionBarVisible
}
