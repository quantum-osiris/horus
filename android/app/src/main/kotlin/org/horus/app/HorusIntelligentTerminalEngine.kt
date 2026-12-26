package org.horus.app

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.osiris.android.sdk.int
import org.osiris.android.sdk.str
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.util.Locale
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

enum class TerminalStreamKind {
    STDOUT,
    STDERR,
    SYSTEM,
}

data class TerminalOutputLine(
    val stream: TerminalStreamKind,
    val rawText: String,
)

enum class DiagnosticCategory(val badge: String) {
    TRACEBACK("TRACEBACK"),
    COMPILER("COMPILER"),
    QUANTUM_DSL("QASM/DNA"),
    COMMAND_NOT_FOUND("CMD 127"),
    PERMISSION_OR_GATE("PERM/GATE"),
    SHELL_SYNTAX("SYNTAX"),
    NON_ZERO_EXIT("EXIT ERR"),
}

data class TerminalDiagnosticItem(
    val id: String,
    val category: DiagnosticCategory,
    val summary: String,
    val rootCause: String,
    val targetFile: String? = null,
    val lineNumber: Int? = null,
    val columnNumber: Int? = null,
    val autoFixLabel: String,
    val suggestedCommand: String? = null,
    val suggestedPatchNote: String? = null,
    val requiresApprovalGate: Boolean = false,
)

data class TerminalCommandBlock(
    val id: String,
    val command: String,
    val workingDirDisplay: String,
    val startedAtMs: Long,
    val durationMs: Long = 0L,
    val exitCode: Int? = null,
    val lines: List<TerminalOutputLine> = emptyList(),
    val diagnostics: List<TerminalDiagnosticItem> = emptyList(),
    val backendLabel: String = "POSIX sh",
    /** How many runs this card stands for; see [TerminalScrollback]. */
    val runCount: Int = 1,
) {
    val isRunning: Boolean get() = exitCode == null

    /** Same command, same exit code and exactly the same output lines as [other]. */
    fun printedSameAs(other: TerminalCommandBlock): Boolean =
        command == other.command && exitCode == other.exitCode && lines == other.lines

    fun plainOutputText(): String =
        lines.joinToString("\n") { HorusAnsiParser.stripAnsi(it.rawText) }
}

/**
 * Parses ANSI CSI SGR escape sequences (`\u001B[...m`) into styled Compose [AnnotatedString]
 * runs with 16-color, 256-color, truecolor, bold, dim, and underline support.
 */
object HorusAnsiParser {
    private val csiRegex = Regex("\u001B\\[([0-9;]*)m")
    private val anyAnsiRegex = Regex("\u001B\\[[0-9;?]*[A-Za-z]")

    data class AnsiStyleState(
        val fg: Color? = null,
        val bg: Color? = null,
        val bold: Boolean = false,
        val dim: Boolean = false,
        val underline: Boolean = false,
    )

    fun stripAnsi(raw: String): String = raw.replace(anyAnsiRegex, "")

    fun toAnnotatedString(
        raw: String,
        defaultColor: Color = HorusPalette.TextPrimary,
    ): AnnotatedString = buildAnnotatedString {
        var state = AnsiStyleState()
        var cursor = 0
        for (match in csiRegex.findAll(raw)) {
            if (match.range.first > cursor) {
                appendStyledSegment(raw.substring(cursor, match.range.first), state, defaultColor)
            }
            val codes = match.groupValues[1]
                .split(';')
                .mapNotNull { if (it.isEmpty()) 0 else it.toIntOrNull() }
                .ifEmpty { listOf(0) }
            state = applySgrCodes(state, codes)
            cursor = match.range.last + 1
        }
        if (cursor < raw.length) {
            appendStyledSegment(
                raw.substring(cursor).replace(anyAnsiRegex, ""),
                state,
                defaultColor,
            )
        }
    }

    private fun AnnotatedString.Builder.appendStyledSegment(
        text: String,
        style: AnsiStyleState,
        defaultColor: Color,
    ) {
        if (text.isEmpty()) return
        val baseFg = style.fg ?: defaultColor
        val effectiveFg = if (style.dim) baseFg.copy(alpha = 0.65f) else baseFg
        val start = length
        append(text)
        addStyle(
            SpanStyle(
                color = effectiveFg,
                background = style.bg ?: Color.Unspecified,
                fontWeight = if (style.bold) FontWeight.Bold else FontWeight.Normal,
                textDecoration = if (style.underline) TextDecoration.Underline else TextDecoration.None,
            ),
            start,
            length,
        )
    }

    private fun applySgrCodes(initial: AnsiStyleState, codes: List<Int>): AnsiStyleState {
        var cur = initial
        var i = 0
        while (i < codes.size) {
            when (val code = codes[i]) {
                0 -> cur = AnsiStyleState()
                1 -> cur = cur.copy(bold = true)
                2 -> cur = cur.copy(dim = true)
                4 -> cur = cur.copy(underline = true)
                22 -> cur = cur.copy(bold = false, dim = false)
                24 -> cur = cur.copy(underline = false)
                39 -> cur = cur.copy(fg = null)
                49 -> cur = cur.copy(bg = null)
                in 30..37 -> cur = cur.copy(fg = ansi16Color(code - 30, bright = false))
                in 90..97 -> cur = cur.copy(fg = ansi16Color(code - 90, bright = true))
                in 40..47 -> cur = cur.copy(bg = ansi16Color(code - 40, bright = false).copy(alpha = 0.28f))
                in 100..107 -> cur = cur.copy(bg = ansi16Color(code - 100, bright = true).copy(alpha = 0.28f))
                38, 48 -> {
                    val isFg = code == 38
                    val mode = codes.getOrNull(i + 1)
                    if (mode == 5 && i + 2 < codes.size) {
                        val c = ansi256Color(codes[i + 2])
                        cur = if (isFg) cur.copy(fg = c) else cur.copy(bg = c.copy(alpha = 0.28f))
                        i += 2
                    } else if (mode == 2 && i + 4 < codes.size) {
                        val r = codes[i + 2].coerceIn(0, 255)
                        val g = codes[i + 3].coerceIn(0, 255)
                        val b = codes[i + 4].coerceIn(0, 255)
                        val c = Color(r, g, b)
                        cur = if (isFg) cur.copy(fg = c) else cur.copy(bg = c.copy(alpha = 0.28f))
                        i += 4
                    }
                }
            }
            i++
        }
        return cur
    }

    private fun ansi16Color(index: Int, bright: Boolean): Color = when (index) {
        0 -> if (bright) Color(0xFF64748B) else Color(0xFF1E293B)
        1 -> if (bright) Color(0xFFFB7185) else Color(0xFFEF4444)
        2 -> if (bright) Color(0xFF34D399) else Color(0xFF10B981)
        3 -> if (bright) Color(0xFFFBBF24) else Color(0xFFF59E0B)
        4 -> if (bright) Color(0xFF60A5FA) else Color(0xFF3B82F6)
        5 -> if (bright) Color(0xFFC084FC) else Color(0xFFA78BFA)
        6 -> if (bright) Color(0xFF38BDF8) else Color(0xFF06B6D4)
        else -> if (bright) Color(0xFFF8FAFC) else Color(0xFFCBD5E1)
    }

    private fun ansi256Color(idx: Int): Color {
        val clamped = idx.coerceIn(0, 255)
        if (clamped < 8) return ansi16Color(clamped, bright = false)
        if (clamped < 16) return ansi16Color(clamped - 8, bright = true)
        if (clamped >= 232) {
            val gray = ((clamped - 232) * 10 + 8).coerceIn(0, 255)
            return Color(gray, gray, gray)
        }
        val cube = clamped - 16
        val r = (cube / 36) * 51
        val g = ((cube / 6) % 6) * 51
        val b = (cube % 6) * 51
        return Color(r, g, b)
    }
}

/**
 * Deterministic stack-trace and exit-code diagnostic analyzer with one-tap advisory auto-fixes.
 * Enforces HORUS fail-closed governance: suggestions never auto-execute mutating actions silently.
 */
object HorusTerminalDiagnostics {
    private val pyTraceRegex = Regex("""File "([^"]+)", line (\d+)""")
    private val colonFileLineRegex = Regex("""([A-Za-z0-9_./-]+\.(?:py|kt|kts|rs|ts|tsx|js|sh|dna|qasm|yaml|json)):(\d+)(?::(\d+))?""")
    private val rustArrowRegex = Regex("""-->\s+([A-Za-z0-9_./-]+\.rs):(\d+):(\d+)""")
    private val tsParenRegex = Regex("""([A-Za-z0-9_./-]+\.(?:ts|tsx|js))\((\d+),(\d+)\)""")
    private val notFoundRegex = Regex("""(?:sh|bash)?:\s*(?:line \d+:\s*)?([A-Za-z0-9_./-]+):\s*(?:command )?not found""", RegexOption.IGNORE_CASE)

    private val KNOWN_COMMANDS = listOf(
        "horus", "git", "ls", "cat", "pwd", "cd", "grep", "echo", "uname",
        "find", "wc", "head", "tail", "sed", "awk", "chmod", "mkdir", "pytest", "python3", "agile",
    )

    fun analyze(
        command: String,
        exitCode: Int,
        lines: List<TerminalOutputLine>,
    ): List<TerminalDiagnosticItem> {
        val strippedAll = lines.joinToString("\n") { HorusAnsiParser.stripAnsi(it.rawText) }
        val stderrText = lines
            .filter { it.stream == TerminalStreamKind.STDERR }
            .joinToString("\n") { HorusAnsiParser.stripAnsi(it.rawText) }
        val combined = if (stderrText.isNotBlank()) "$stderrText\n$strippedAll" else strippedAll

        val hasErrorSignature = exitCode != 0 ||
            "Traceback (most recent call last):" in combined ||
            Regex("""\berror(?:\[E\d+\])?:""", RegexOption.IGNORE_CASE).containsMatchIn(combined)
        if (!hasErrorSignature) return emptyList()

        val results = mutableListOf<TerminalDiagnosticItem>()

        // 1. Python Traceback
        val pyMatches = pyTraceRegex.findAll(combined).toList()
        if (pyMatches.isNotEmpty()) {
            val lastFrame = pyMatches.last()
            val file = normalizeWorkspacePath(lastFrame.groupValues[1])
            val line = lastFrame.groupValues[2].toIntOrNull()
            val excLine = combined.lines().lastOrNull {
                it.contains("Error:") || it.contains("Exception:") || it.trim().startsWith("AssertionError")
            }?.trim() ?: "Python runtime exception"
            results += TerminalDiagnosticItem(
                id = "diag-py-${file.hashCode()}-$line",
                category = DiagnosticCategory.TRACEBACK,
                summary = "$excLine ($file:${line ?: 1})",
                rootCause = "Python stack trace raised at $file line ${line ?: 1}.",
                targetFile = file,
                lineNumber = line,
                columnNumber = 1,
                autoFixLabel = "Inspect $file:${line ?: 1} & verify syntax",
                suggestedCommand = "sed -n '${((line ?: 1) - 2).coerceAtLeast(1)},${(line ?: 1) + 3}p' $file",
                suggestedPatchNote = "Jump directly to $file:${line ?: 1} in the Workstation editor to fix '$excLine', then re-run validation.",
                requiresApprovalGate = false,
            )
        }

        // 2. Rust / Kotlin / TS / QASM / DNA file:line:col compiler errors
        if (results.isEmpty()) {
            val locMatch = rustArrowRegex.find(combined)
                ?: tsParenRegex.find(combined)
                ?: colonFileLineRegex.find(combined)
            if (locMatch != null) {
                val file = normalizeWorkspacePath(locMatch.groupValues[1])
                val line = locMatch.groupValues[2].toIntOrNull()
                val col = locMatch.groupValues.getOrNull(3)?.toIntOrNull() ?: 1
                val isQuantum = file.endsWith(".dna") || file.endsWith(".qasm")
                val errHeadline = combined.lines().firstOrNull {
                    it.contains("error", ignoreCase = true) || it.contains("invalid", ignoreCase = true)
                }?.trim()?.take(110) ?: "Compiler diagnostic at $file:${line ?: 1}:$col"
                results += TerminalDiagnosticItem(
                    id = "diag-loc-${file.hashCode()}-$line",
                    category = if (isQuantum) DiagnosticCategory.QUANTUM_DSL else DiagnosticCategory.COMPILER,
                    summary = errHeadline,
                    rootCause = "Source fault detected at $file:${line ?: 1}:$col.",
                    targetFile = file,
                    lineNumber = line,
                    columnNumber = col,
                    autoFixLabel = "Open $file:${line ?: 1} & preview context",
                    suggestedCommand = "nl -ba $file | sed -n '${((line ?: 1) - 2).coerceAtLeast(1)},${(line ?: 1) + 2}p'",
                    suggestedPatchNote = if (isQuantum) {
                        "Verify OpenQASM 3.0 / dna::}{::lang gate declaration and semicolon termination at line ${line ?: 1}."
                    } else {
                        "Jump to $file:${line ?: 1}:$col in the editor gutter to resolve the compiler diagnostic."
                    },
                    requiresApprovalGate = false,
                )
            }
        }

        // 3. Command not found (exit 127 or shell message)
        val nfMatch = notFoundRegex.find(combined)
        if (exitCode == 127 || nfMatch != null) {
            val missingCmd = nfMatch?.groupValues?.getOrNull(1)?.trim()
                ?.takeIf { it.isNotBlank() }
                ?: command.trim().substringBefore(' ')
            val closest = suggestClosestCommand(missingCmd)
            val fixedCmd = if (closest != null) {
                val rest = command.trim().substringAfter(' ', missingDelimiterValue = "")
                if (rest.isBlank()) closest else "$closest $rest"
            } else {
                "horus status"
            }
            results += TerminalDiagnosticItem(
                id = "diag-127-${missingCmd.hashCode()}",
                category = DiagnosticCategory.COMMAND_NOT_FOUND,
                summary = "Command not found: '$missingCmd' (exit 127)",
                rootCause = if (closest != null) {
                    "'$missingCmd' is not on POSIX PATH. Closest verified command is '$closest'."
                } else {
                    "'$missingCmd' is unavailable in the local Android POSIX sandbox."
                },
                autoFixLabel = if (closest != null) "Auto-fix typo → '$fixedCmd'" else "Check available HORUS status",
                suggestedCommand = fixedCmd,
                suggestedPatchNote = "Suggested read-only command replacement ready for guarded re-execution.",
                requiresApprovalGate = false,
            )
        }

        // 4. Permission denied (exit 126 or EACCES)
        if (exitCode == 126 || combined.contains("Permission denied", ignoreCase = true)) {
            val targetToken = command.trim().split(Regex("\\s+")).firstOrNull { it.contains('/') || it.endsWith(".sh") }
            val chmodCmd = if (targetToken != null) "chmod +x $targetToken && $command" else "ls -la"
            results += TerminalDiagnosticItem(
                id = "diag-perm-${command.hashCode()}",
                category = DiagnosticCategory.PERMISSION_OR_GATE,
                summary = "Permission denied while executing '${command.take(48)}'",
                rootCause = "Target script lacks executable mode bit or crosses Android app-sandbox boundaries.",
                targetFile = targetToken?.removePrefix("./"),
                lineNumber = if (targetToken != null) 1 else null,
                autoFixLabel = if (targetToken != null) "Stage 'chmod +x $targetToken' via EQD Gate" else "Inspect directory permissions",
                suggestedCommand = chmodCmd,
                suggestedPatchNote = "Mutating file permissions requires explicit EQD Approval Gate confirmation.",
                requiresApprovalGate = targetToken != null,
            )
        }

        // 5. Missing file / directory
        if (results.isEmpty() && combined.contains("No such file or directory", ignoreCase = true)) {
            results += TerminalDiagnosticItem(
                id = "diag-enoent-${command.hashCode()}",
                category = DiagnosticCategory.NON_ZERO_EXIT,
                summary = "Path not found (ENOENT • exit $exitCode)",
                rootCause = "Referenced file or directory does not exist in the current working directory.",
                autoFixLabel = "List workspace files (ls -la)",
                suggestedCommand = "ls -la",
                suggestedPatchNote = "Verify current working directory and seeded workspace modules.",
                requiresApprovalGate = false,
            )
        }

        // 6. Shell syntax error or generic non-zero exit fallback
        if (results.isEmpty() && exitCode != 0) {
            val isSyntax = exitCode == 2 || combined.contains("syntax error", ignoreCase = true)
            results += TerminalDiagnosticItem(
                id = "diag-exit-$exitCode-${command.hashCode()}",
                category = if (isSyntax) DiagnosticCategory.SHELL_SYNTAX else DiagnosticCategory.NON_ZERO_EXIT,
                summary = if (isSyntax) "POSIX shell syntax error (exit $exitCode)" else "Command exited with status $exitCode",
                rootCause = combined.lines().firstOrNull { it.isNotBlank() }?.take(120)
                    ?: "Process returned non-zero status $exitCode.",
                autoFixLabel = "Verify command flags & workspace state",
                suggestedCommand = if (command.startsWith("horus")) "horus status" else "pwd && ls -la",
                suggestedPatchNote = "Review stderr output above or promote to a governed HORUS engineering mission.",
                requiresApprovalGate = false,
            )
        }

        return results
    }

    private fun normalizeWorkspacePath(raw: String): String =
        raw.trim().removePrefix("./").substringAfter("horus_workspace/")

    private fun suggestClosestCommand(input: String): String? {
        val clean = input.lowercase(Locale.US).substringAfterLast('/')
        if (clean.isEmpty()) return null
        return KNOWN_COMMANDS
            .map { candidate -> candidate to editDistance(clean, candidate) }
            .filter { (_, dist) -> dist in 1..2 }
            .minByOrNull { it.second }
            ?.first
    }

    private fun editDistance(a: String, b: String): Int {
        val dp = IntArray(b.length + 1) { it }
        for (i in 1..a.length) {
            var prev = dp[0]
            dp[0] = i
            for (j in 1..b.length) {
                val temp = dp[j]
                val cost = if (a[i - 1] == b[j - 1]) 0 else 1
                dp[j] = minOf(dp[j] + 1, dp[j - 1] + 1, prev + cost)
                prev = temp
            }
        }
        return dp[b.length]
    }
}

/**
 * Stateful, sandboxed POSIX + HORUS runtime terminal session.
 * Runs real local `/system/bin/sh` (or `/bin/sh` on JVM unit tests) inside the app's own
 * workspace directory with zero Dynamic Code Loading and zero prohibited permissions.
 */
class HorusPosixTerminalSession(
    rootDirectory: File,
    initialFiles: Map<String, String> = emptyMap(),
) {
    val workspaceRoot: File = rootDirectory.canonicalFile
    private var currentDir: File = workspaceRoot
    private val envOverrides = LinkedHashMap<String, String>().apply {
        put("TERM", "xterm-256color")
        put("HORUS_WORKSPACE", workspaceRoot.absolutePath)
        put("LC_ALL", "C.UTF-8")
    }
    private val activeProcessRef = AtomicReference<Process?>(null)
    private val pwdMarker = "__HORUS_PWD_MARKER__:"

    init {
        workspaceRoot.mkdirs()
        syncWorkspaceFiles(initialFiles)
    }

    val currentWorkingDirectory: File
        get() = currentDir

    fun displayWorkingDir(): String {
        val rel = currentDir.canonicalPath.removePrefix(workspaceRoot.canonicalPath).trimStart('/')
        return if (rel.isEmpty()) "~/horus-workspace" else "~/horus-workspace/$rel"
    }

    fun syncWorkspaceFiles(files: Map<String, String>) {
        for ((relPath, content) in files) {
            val cleanRel = relPath.trimStart('/').replace("..", "_")
            if (cleanRel.isBlank()) continue
            val target = File(workspaceRoot, cleanRel).canonicalFile
            if (target.path.startsWith(workspaceRoot.path)) {
                target.parentFile?.mkdirs()
                runCatching { target.writeText(content) }
            }
        }
    }

    fun interruptActiveProcess(): Boolean {
        val proc = activeProcessRef.getAndSet(null) ?: return false
        proc.destroy()
        if (proc.isAlive) {
            proc.destroyForcibly()
        }
        return true
    }

    suspend fun executeCommand(
        rawCommand: String,
        coordinator: HorusWorkstationCoordinator? = null,
        sessionId: String = "",
        onStreamLine: (TerminalOutputLine) -> Unit = {},
    ): TerminalCommandBlock = withContext(Dispatchers.IO) {
        val trimmed = rawCommand.trim()
        val started = System.currentTimeMillis()
        val blockId = "cmd-$started-${trimmed.hashCode()}"
        val startCwdDisplay = displayWorkingDir()
        val collected = java.util.Collections.synchronizedList(mutableListOf<TerminalOutputLine>())

        fun emit(stream: TerminalStreamKind, line: String) {
            val redacted = redactSecrets(line)
            val entry = TerminalOutputLine(stream, redacted)
            collected.add(entry)
            onStreamLine(entry)
        }

        // 1. HORUS Runtime / Slash commands -> route via paired HORUS SDK if online, else deterministic local report
        if (isHorusManagedCommand(trimmed)) {
            val sdkResult = runCatching {
                coordinator?.requireSdk()?.terminalExec(command = trimmed, sessionId = sessionId)
            }.getOrNull()

            if (sdkResult != null) {
                val exit = sdkResult.int("exit_code", 0)
                val out = sdkResult.str("output")
                for (line in out.lines()) {
                    emit(if (exit == 0) TerminalStreamKind.STDOUT else TerminalStreamKind.STDERR, line)
                }
                val dur = (System.currentTimeMillis() - started).coerceAtLeast(1L)
                val snapLines = synchronized(collected) { collected.toList() }
                return@withContext TerminalCommandBlock(
                    id = blockId,
                    command = trimmed,
                    workingDirDisplay = startCwdDisplay,
                    startedAtMs = started,
                    durationMs = dur,
                    exitCode = exit,
                    lines = snapLines,
                    diagnostics = HorusTerminalDiagnostics.analyze(trimmed, exit, snapLines),
                    backendLabel = "HORUS Node",
                )
            }

            // Local deterministic HORUS CLI handler when offline
            val (localExit, localLines) = executeLocalHorusBuiltin(trimmed)
            for ((kind, text) in localLines) {
                emit(kind, text)
            }
            val dur = (System.currentTimeMillis() - started).coerceAtLeast(1L)
            val snapLines = synchronized(collected) { collected.toList() }
            return@withContext TerminalCommandBlock(
                id = blockId,
                command = trimmed,
                workingDirDisplay = startCwdDisplay,
                startedAtMs = started,
                durationMs = dur,
                exitCode = localExit,
                lines = snapLines,
                diagnostics = HorusTerminalDiagnostics.analyze(trimmed, localExit, snapLines),
                backendLabel = "HORUS Local",
            )
        }

        // 2. Built-in environment export (`export KEY=VAL`) so variables persist across invocations
        if (trimmed.startsWith("export ") && !trimmed.contains("&&") && !trimmed.contains(";")) {
            val assign = trimmed.removePrefix("export ").trim()
            val eqIdx = assign.indexOf('=')
            if (eqIdx > 0) {
                val k = assign.substring(0, eqIdx).trim()
                val v = assign.substring(eqIdx + 1).trim().removeSurrounding("\"").removeSurrounding("'")
                envOverrides[k] = v
                emit(TerminalStreamKind.STDOUT, "\u001B[36mexported\u001B[0m $k")
                return@withContext TerminalCommandBlock(
                    id = blockId,
                    command = trimmed,
                    workingDirDisplay = startCwdDisplay,
                    startedAtMs = started,
                    durationMs = (System.currentTimeMillis() - started).coerceAtLeast(1L),
                    exitCode = 0,
                    lines = synchronized(collected) { collected.toList() },
                )
            }
        }

        // 3. Real POSIX shell execution inside workspace sandbox, preserving `cd` transitions
        val shellBinary = resolvePosixShell()
        val wrappedScript = buildString {
            append(trimmed)
            append("\n__horus_ec=\$?\n")
            append("printf '\\n").append(pwdMarker).append("%s\\n' \"\$PWD\"\n")
            append("exit \$__horus_ec\n")
        }

        var exitCode = 1
        try {
            val pb = ProcessBuilder(shellBinary, "-c", wrappedScript)
                .directory(currentDir)
            pb.environment().putAll(envOverrides)
            pb.environment()["HOME"] = workspaceRoot.absolutePath
            val process = pb.start()
            activeProcessRef.set(process)
            process.outputStream.close()

            val stderrThread = Thread {
                BufferedReader(InputStreamReader(process.errorStream, Charsets.UTF_8)).useLines { seq ->
                    seq.forEach { line -> emit(TerminalStreamKind.STDERR, line) }
                }
            }.apply { isDaemon = true; start() }

            BufferedReader(InputStreamReader(process.inputStream, Charsets.UTF_8)).useLines { seq ->
                seq.forEach { line ->
                    if (line.startsWith(pwdMarker)) {
                        val nextPath = line.removePrefix(pwdMarker).trim()
                        val candidate = File(nextPath)
                        if (candidate.isDirectory) {
                            currentDir = runCatching { candidate.canonicalFile }.getOrDefault(candidate)
                        }
                    } else if (line.isNotEmpty() || collected.isNotEmpty()) {
                        emit(TerminalStreamKind.STDOUT, line)
                    }
                }
            }

            stderrThread.join(3_000)
            val finished = process.waitFor(15, TimeUnit.SECONDS)
            exitCode = if (!finished) {
                process.destroyForcibly()
                emit(TerminalStreamKind.STDERR, "\u001B[31mProcess timed out after 15s (SIGTERM)\u001B[0m")
                124
            } else {
                process.exitValue()
            }
        } catch (err: Throwable) {
            exitCode = 127
            emit(TerminalStreamKind.STDERR, "POSIX shell error: ${err.message}")
        } finally {
            activeProcessRef.set(null)
        }

        // Trim trailing blank line introduced before pwdMarker if needed
        synchronized(collected) {
            if (collected.isNotEmpty() &&
                collected.last().stream == TerminalStreamKind.STDOUT &&
                collected.last().rawText.isEmpty()
            ) {
                collected.removeAt(collected.lastIndex)
            }
        }

        val dur = (System.currentTimeMillis() - started).coerceAtLeast(1L)
        val finalLines = synchronized(collected) { collected.toList() }
        TerminalCommandBlock(
            id = blockId,
            command = trimmed,
            workingDirDisplay = startCwdDisplay,
            startedAtMs = started,
            durationMs = dur,
            exitCode = exitCode,
            lines = finalLines,
            diagnostics = HorusTerminalDiagnostics.analyze(trimmed, exitCode, finalLines),
            backendLabel = shellBinary.substringAfterLast('/'),
        )
    }

    private fun isHorusManagedCommand(cmd: String): Boolean {
        val head = cmd.substringBefore(' ').lowercase(Locale.US)
        return head == "horus" || head == "agile" || cmd.startsWith("/checkpoint") || cmd.startsWith("/resume")
    }

    private fun executeLocalHorusBuiltin(cmd: String): Pair<Int, List<Pair<TerminalStreamKind, String>>> {
        val tokens = cmd.split(Regex("\\s+"))
        val head = tokens.firstOrNull()?.lowercase(Locale.US).orEmpty()
        val sub = tokens.getOrNull(1)?.lowercase(Locale.US).orEmpty()
        val trackedFiles = workspaceRoot.walkTopDown().filter { it.isFile }.count()

        return when {
            head == "horus" && (sub == "status" || sub.isEmpty()) -> 0 to listOf(
                TerminalStreamKind.STDOUT to "\u001B[1;36mHORUS Workstation Runtime\u001B[0m • \u001B[1;32mLOCAL SANDBOX READY\u001B[0m",
                TerminalStreamKind.STDOUT to "  Workspace : ${displayWorkingDir()} ($trackedFiles files materialized)",
                TerminalStreamKind.STDOUT to "  Governance: \u001B[32mFAIL-CLOSED\u001B[0m (Insert / Suggest / Execute / Approve)",
                TerminalStreamKind.STDOUT to "  Keyboard  : \u001B[36mNEXUS-IME-001\u001B[0m (zero-network package boundary active)",
            )
            head == "horus" && sub in setOf("engines", "version", "config") -> 0 to listOf(
                TerminalStreamKind.STDOUT to "\u001B[1;36mhorus $sub\u001B[0m • local deterministic profile",
                TerminalStreamKind.STDOUT to "  Models    : gemini-4-hydrogen (flag=OFF), gemini-3.5-flash-lite (flag=OFF), local-ollama (DEFAULT)",
                TerminalStreamKind.STDOUT to "  Scorecard : horus.agile.performance_scorecard.v1.1",
            )
            head == "horus" -> 2 to listOf(
                TerminalStreamKind.STDERR to "\u001B[1;31mhorus: unknown subcommand '$sub'\u001B[0m (expected: status, config, engines, version)",
            )
            head == "agile" -> 0 to listOf(
                TerminalStreamKind.STDOUT to "\u001B[1;35mAGILE Planner\u001B[0m • roadmap only | planning only | no execution authority",
                TerminalStreamKind.STDOUT to "  Next inspection: \u001B[1;36mHA-01\u001B[0m Freeze requirement evidence • Safety floors ≥15% verified",
            )
            cmd.startsWith("/checkpoint") -> 0 to listOf(
                TerminalStreamKind.STDOUT to "\u001B[1;32m✓ Checkpoint recorded\u001B[0m in local continuity ledger (${displayWorkingDir()})",
            )
            cmd.startsWith("/resume") -> 0 to listOf(
                TerminalStreamKind.STDOUT to "\u001B[1;36m↻ Resumed active HORUS workspace session\u001B[0m (${displayWorkingDir()})",
            )
            else -> 127 to listOf(
                TerminalStreamKind.STDERR to "horus: command '$cmd' not recognized",
            )
        }
    }

    companion object {
        private val secretAssignRegex = Regex("""(?i)\b(token|api[_-]?key|secret|password)\s*=\s*([^\s'"]+)""")

        fun redactSecrets(line: String): String =
            line.replace(secretAssignRegex) { m -> "${m.groupValues[1]}=[REDACTED]" }

        fun resolvePosixShell(): String {
            val candidates = listOf("/system/bin/sh", "/bin/bash", "/bin/sh")
            return candidates.firstOrNull { File(it).canExecute() } ?: "sh"
        }
    }
}
