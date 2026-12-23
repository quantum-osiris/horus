package org.osiris.android.execution.local

import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.charset.StandardCharsets
import java.util.concurrent.TimeUnit

/**
 * Outcome of one governed local process execution.
 *
 * [started] is false when the runtime could not create the process at all (missing binary,
 * permission denied, bad working directory). That is distinct from a process that started and
 * exited non-zero, and must not be reported as either success or as "no effect".
 */
data class LocalProcessResult(
    val started: Boolean,
    val exitCode: Int,
    val stdout: String,
    val stderr: String,
    val timedOut: Boolean,
    val durationMs: Long,
    val errorDetail: String? = null
)

/**
 * Seam for governed local execution. Production uses [ProcessBuilderLocalProcessRunner]; tests
 * inject a deterministic runner so they stay offline and hermetic.
 */
fun interface LocalProcessRunner {
    fun run(
        argv: List<String>,
        workingDirectory: String,
        timeoutMs: Long,
        environment: Map<String, String>
    ): LocalProcessResult
}

/**
 * Real process execution with no shell, a scrubbed environment, a wall-clock deadline and a
 * bounded output buffer.
 *
 * Safety properties:
 *  - `argv` is an explicit list; no shell is involved, so no metacharacter can be interpreted.
 *  - the environment is supplied by the caller, so credentials in the ambient environment are
 *    not inherited by the child.
 *  - the process group is force-destroyed when the deadline expires.
 *  - stdout/stderr are captured with a hard byte cap so a hostile program cannot exhaust memory.
 */
object ProcessBuilderLocalProcessRunner : LocalProcessRunner {

    private const val MAX_CAPTURE_BYTES = 1_000_000

    override fun run(
        argv: List<String>,
        workingDirectory: String,
        timeoutMs: Long,
        environment: Map<String, String>
    ): LocalProcessResult {
        if (argv.isEmpty()) {
            return LocalProcessResult(
                started = false,
                exitCode = -1,
                stdout = "",
                stderr = "",
                timedOut = false,
                durationMs = 0L,
                errorDetail = "empty argv"
            )
        }
        val workdir = File(workingDirectory)
        if (!workdir.isDirectory) {
            return LocalProcessResult(
                started = false,
                exitCode = -1,
                stdout = "",
                stderr = "",
                timedOut = false,
                durationMs = 0L,
                errorDetail = "working directory does not exist: $workingDirectory"
            )
        }

        val startedAt = System.nanoTime()
        val process = try {
            ProcessBuilder(argv)
                .directory(workdir)
                .apply {
                    environment().clear()
                    environment().putAll(environment)
                }
                .redirectErrorStream(false)
                .start()
        } catch (e: Throwable) {
            return LocalProcessResult(
                started = false,
                exitCode = -1,
                stdout = "",
                stderr = "",
                timedOut = false,
                durationMs = elapsedMs(startedAt),
                errorDetail = "${e.javaClass.simpleName}: ${e.message ?: "process start failed"}"
            )
        }

        val stdoutCapture = StreamCapture(process.inputStream)
        val stderrCapture = StreamCapture(process.errorStream)
        stdoutCapture.start()
        stderrCapture.start()

        val finished = process.waitFor(timeoutMs, TimeUnit.MILLISECONDS)
        var timedOut = false
        if (!finished) {
            timedOut = true
            process.destroy()
            if (!process.waitFor(2, TimeUnit.SECONDS)) {
                process.destroyForcibly()
            }
        }
        stdoutCapture.join(2_000)
        stderrCapture.join(2_000)

        val exitCode = if (timedOut) -1 else runCatching { process.exitValue() }.getOrDefault(-1)
        return LocalProcessResult(
            started = true,
            exitCode = exitCode,
            stdout = stdoutCapture.text(),
            stderr = stderrCapture.text(),
            timedOut = timedOut,
            durationMs = elapsedMs(startedAt),
            errorDetail = if (timedOut) "wall-clock deadline ${timeoutMs}ms exceeded" else null
        )
    }

    private fun elapsedMs(startedAt: Long): Long = (System.nanoTime() - startedAt) / 1_000_000L

    private class StreamCapture(private val stream: java.io.InputStream) {
        private val buffer = ByteArrayOutputStream()
        private val thread = Thread {
            runCatching {
                val chunk = ByteArray(8_192)
                while (true) {
                    val read = stream.read(chunk)
                    if (read < 0) break
                    synchronized(buffer) {
                        val room = MAX_CAPTURE_BYTES - buffer.size()
                        if (room > 0) buffer.write(chunk, 0, minOf(room, read))
                    }
                }
            }
        }.apply { isDaemon = true }

        fun start() = thread.start()
        fun join(timeoutMs: Long) = thread.join(timeoutMs)
        fun text(): String = synchronized(buffer) {
            buffer.toByteArray().toString(StandardCharsets.UTF_8)
        }
    }
}
