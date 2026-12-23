package org.osiris.android.bridge.proot

import kotlinx.serialization.Serializable
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode
import java.io.File
import java.util.concurrent.TimeUnit

@Serializable
enum class ProotSandboxStatus {
    SANDBOX_READY,
    BLOCKED_BINARY_MISSING,
    BLOCKED_SHIM_BYPASS_DETECTED,
    BLOCKED_NESTED_PTRACE_CONFLICT,
    BLOCKED_LOADER_MISSING_OR_NOEXEC,
    BLOCKED_TMP_DIR_UNWRITABLE,
    BLOCKED_CONTAINMENT_PROBE_FAILED
}

@Serializable
data class ProotDiagnosisReport(
    val status: ProotSandboxStatus,
    val prootBinaryPath: String?,
    val loaderBinaryPath: String?,
    val prootTmpDir: String?,
    val tracerPid: Int,
    val detail: String,
    val modelAvailabilityIndependent: Boolean = true,
    val allowUnsandboxedFallback: Boolean = ALLOW_UNSANDBOXED_FALLBACK
) {
    val isSandboxOperational: Boolean
        get() = status == ProotSandboxStatus.SANDBOX_READY && !allowUnsandboxedFallback

    companion object {
        const val ALLOW_UNSANDBOXED_FALLBACK: Boolean = false
    }
}

/**
 * Independent PRoot Loader & Containment Diagnostics (Requirement 11).
 *
 * Diagnoses PRoot failures completely independently of Ollama/model state:
 * 1. Detects fake `proot_shim` shell scripts that strip `-b` and exec unsandboxed (`#` shebang vs `\x7fELF`).
 * 2. Reads `TracerPid` from `/proc/self/status` to detect nested `proot-distro` `ptrace` collisions
 *    (which manifest in PRoot as `"the loader was not found"` / `EPERM`).
 * 3. Validates the ELF header and executable bit on `PROOT_LOADER` (`$PREFIX/libexec/proot/loader`).
 * 4. Validates `PROOT_TMP_DIR` writability (`$PREFIX/tmp` on Android 14-17 W^X, avoiding nonexistent `/tmp`).
 * 5. Optionally executes a real decoy `-b` bind-mount containment probe.
 *
 * Invariant: NEVER substitutes unrestricted execution for a failed sandbox.
 */
object ProotSandboxProbe {

    private val ELF_MAGIC = byteArrayOf(0x7F, 'E'.code.toByte(), 'L'.code.toByte(), 'F'.code.toByte())

    fun parseTracerPid(procSelfStatusText: String): Int {
        for (line in procSelfStatusText.lineSequence()) {
            if (line.startsWith("TracerPid:")) {
                return line.substringAfter("TracerPid:").trim().toIntOrNull() ?: 0
            }
        }
        return 0
    }

    fun isRealElfBinary(file: File): Boolean {
        if (!file.isFile || !file.canRead()) return false
        return try {
            val header = ByteArray(4)
            val read = file.inputStream().use { it.read(header) }
            read == 4 && header.contentEquals(ELF_MAGIC)
        } catch (_: Exception) {
            false
        }
    }

    fun isShellShimBypass(file: File): Boolean {
        if (!file.isFile || !file.canRead()) return false
        if (file.name.contains("shim", ignoreCase = true)) return true
        return try {
            val bytes = file.inputStream().use { stream ->
                val buf = ByteArray(512)
                val n = stream.read(buf)
                if (n <= 0) ByteArray(0) else buf.copyOf(n)
            }
            val head = String(bytes, Charsets.UTF_8)
            head.startsWith("#!") && (head.contains("shift 2") || head.contains("exec \"\$@\""))
        } catch (_: Exception) {
            false
        }
    }

    fun diagnose(
        explicitProotPath: String? = System.getenv("PROOT_BIN"),
        explicitLoaderPath: String? = System.getenv("PROOT_LOADER"),
        termuxPrefix: String? = System.getenv("PREFIX"),
        explicitTmpDir: String? = System.getenv("PROOT_TMP_DIR"),
        procStatusFile: File = File("/proc/self/status"),
        runLiveContainmentProbe: Boolean = false
    ): ProotDiagnosisReport {
        val tracerPid = if (procStatusFile.isFile && procStatusFile.canRead()) {
            runCatching { parseTracerPid(procStatusFile.readText(Charsets.UTF_8)) }.getOrDefault(0)
        } else {
            0
        }

        // 1. Resolve candidate proot path
        val candidates = buildList {
            if (!explicitProotPath.isNullOrBlank()) add(File(explicitProotPath))
            if (!termuxPrefix.isNullOrBlank()) add(File(termuxPrefix, "bin/proot"))
            System.getenv("PATH")?.split(File.pathSeparator)?.forEach { dir ->
                if (dir.isNotBlank()) add(File(dir, "proot"))
            }
        }
        val prootFile = candidates.firstOrNull { it.exists() }
            ?: return ProotDiagnosisReport(
                status = ProotSandboxStatus.BLOCKED_BINARY_MISSING,
                prootBinaryPath = null,
                loaderBinaryPath = null,
                prootTmpDir = null,
                tracerPid = tracerPid,
                detail = "No proot binary found in PROOT_BIN, Termux PREFIX, or PATH; unsandboxed fallback is prohibited."
            )

        // 2. Reject proot_shim or non-ELF scripts
        if (isShellShimBypass(prootFile) || !isRealElfBinary(prootFile) || !prootFile.canExecute()) {
            return ProotDiagnosisReport(
                status = ProotSandboxStatus.BLOCKED_SHIM_BYPASS_DETECTED,
                prootBinaryPath = prootFile.absolutePath,
                loaderBinaryPath = null,
                prootTmpDir = null,
                tracerPid = tracerPid,
                detail = "Candidate '${prootFile.absolutePath}' is a non-ELF script or shim bypass; refusing unsandboxed execution."
            )
        }

        // 3. Detect nested ptrace / proot-distro collision BEFORE invoking loader
        if (tracerPid > 0) {
            return ProotDiagnosisReport(
                status = ProotSandboxStatus.BLOCKED_NESTED_PTRACE_CONFLICT,
                prootBinaryPath = prootFile.absolutePath,
                loaderBinaryPath = explicitLoaderPath,
                prootTmpDir = explicitTmpDir,
                tracerPid = tracerPid,
                detail = "Process is already ptraced (TracerPid=$tracerPid, e.g. inside proot-distro); nested proot cannot attach loader."
            )
        }

        // 4. Verify PROOT_LOADER ELF binary when on Termux or explicitly configured
        val loaderCandidates = buildList {
            if (!explicitLoaderPath.isNullOrBlank()) add(File(explicitLoaderPath))
            if (!termuxPrefix.isNullOrBlank()) {
                add(File(termuxPrefix, "libexec/proot/loader"))
                add(File(termuxPrefix, "libexec/proot/loader64"))
            }
            val inferredPrefix = prootFile.parentFile?.parentFile
            if (inferredPrefix != null) {
                add(File(inferredPrefix, "libexec/proot/loader"))
            }
        }
        val resolvedLoader = loaderCandidates.firstOrNull { it.exists() }
        if ((!explicitLoaderPath.isNullOrBlank() || !termuxPrefix.isNullOrBlank()) &&
            (resolvedLoader == null || !resolvedLoader.canExecute() || !isRealElfBinary(resolvedLoader))
        ) {
            return ProotDiagnosisReport(
                status = ProotSandboxStatus.BLOCKED_LOADER_MISSING_OR_NOEXEC,
                prootBinaryPath = prootFile.absolutePath,
                loaderBinaryPath = resolvedLoader?.absolutePath ?: explicitLoaderPath,
                prootTmpDir = explicitTmpDir,
                tracerPid = tracerPid,
                detail = "PRoot ELF loader missing or mounted noexec under '${resolvedLoader?.absolutePath ?: explicitLoaderPath}'."
            )
        }

        // 5. Verify PROOT_TMP_DIR writability (Android 14-17 lacks /tmp)
        val tmpDirFile = when {
            !explicitTmpDir.isNullOrBlank() -> File(explicitTmpDir)
            !termuxPrefix.isNullOrBlank() -> File(termuxPrefix, "tmp")
            else -> File(System.getProperty("java.io.tmpdir") ?: "/tmp")
        }
        if (!tmpDirFile.isDirectory || !tmpDirFile.canWrite()) {
            return ProotDiagnosisReport(
                status = ProotSandboxStatus.BLOCKED_TMP_DIR_UNWRITABLE,
                prootBinaryPath = prootFile.absolutePath,
                loaderBinaryPath = resolvedLoader?.absolutePath,
                prootTmpDir = tmpDirFile.absolutePath,
                tracerPid = tracerPid,
                detail = "PROOT_TMP_DIR '${tmpDirFile.absolutePath}' is missing or unwritable."
            )
        }

        // 6. Optional live containment probe (verifies real -b decoy mount hides protected file)
        if (runLiveContainmentProbe) {
            val probeDir = File(tmpDirFile, "osiris_proot_probe_${System.nanoTime()}")
            val realProtected = File(probeDir, "protected")
            val decoyDir = File(probeDir, "decoy")
            try {
                realProtected.mkdirs()
                decoyDir.mkdirs()
                File(realProtected, "sentinel.txt").writeText("REAL_SENTINEL", Charsets.UTF_8)

                val pb = ProcessBuilder(
                    prootFile.absolutePath,
                    "-b",
                    "${decoyDir.absolutePath}:${realProtected.absolutePath}",
                    "/bin/sh",
                    "-c",
                    "test ! -f '${realProtected.absolutePath}/sentinel.txt' && echo PROOT_CONTAINMENT_OK"
                )
                pb.environment()["PROOT_TMP_DIR"] = tmpDirFile.absolutePath
                resolvedLoader?.let { pb.environment()["PROOT_LOADER"] = it.absolutePath }
                pb.redirectErrorStream(true)

                val proc = pb.start()
                val finished = proc.waitFor(10, TimeUnit.SECONDS)
                val out = proc.inputStream.bufferedReader(Charsets.UTF_8).readText().trim()
                if (!finished || proc.exitValue() != 0 || !out.contains("PROOT_CONTAINMENT_OK")) {
                    if (!finished) proc.destroyForcibly()
                    return ProotDiagnosisReport(
                        status = ProotSandboxStatus.BLOCKED_CONTAINMENT_PROBE_FAILED,
                        prootBinaryPath = prootFile.absolutePath,
                        loaderBinaryPath = resolvedLoader?.absolutePath,
                        prootTmpDir = tmpDirFile.absolutePath,
                        tracerPid = tracerPid,
                        detail = "Live proot -b containment probe failed: ${out.take(180)}"
                    )
                }
            } catch (e: Exception) {
                return ProotDiagnosisReport(
                    status = ProotSandboxStatus.BLOCKED_CONTAINMENT_PROBE_FAILED,
                    prootBinaryPath = prootFile.absolutePath,
                    loaderBinaryPath = resolvedLoader?.absolutePath,
                    prootTmpDir = tmpDirFile.absolutePath,
                    tracerPid = tracerPid,
                    detail = "Exception running proot containment probe: ${e.message}"
                )
            } finally {
                probeDir.deleteRecursively()
            }
        }

        return ProotDiagnosisReport(
            status = ProotSandboxStatus.SANDBOX_READY,
            prootBinaryPath = prootFile.absolutePath,
            loaderBinaryPath = resolvedLoader?.absolutePath,
            prootTmpDir = tmpDirFile.absolutePath,
            tracerPid = tracerPid,
            detail = "PRoot ELF binary, loader, and PROOT_TMP_DIR verified."
        )
    }

    fun requireOperationalSandbox(report: ProotDiagnosisReport) {
        if (!report.isSandboxOperational) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_CAPABILITY_DENIED,
                "Sandbox unavailable (${report.status}): ${report.detail}"
            )
        }
    }
}
