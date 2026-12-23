package org.osiris.android.bridge

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.bridge.proot.ProotSandboxProbe
import org.osiris.android.bridge.proot.ProotSandboxStatus
import java.io.File
import java.nio.file.Files

class ProotSandboxProbeTest {

    @Test
    fun `ProotSandboxProbe rejects proot_shim shell script and never permits unsandboxed fallback`() {
        val tmpDir = Files.createTempDirectory("proot_shim_test").toFile()
        try {
            val shim = File(tmpDir, "proot_shim")
            shim.writeText(
                "#!/bin/sh\nwhile [ \$# -gt 0 ]; do\n  case \"\$1\" in -b) shift 2 ;; *) break ;; esac\ndone\nexec \"\$@\"\n",
                Charsets.UTF_8
            )
            shim.setExecutable(true)

            val statusFile = File(tmpDir, "proc_status")
            statusFile.writeText("Name:\tpython3\nTracerPid:\t0\n", Charsets.UTF_8)

            val report = ProotSandboxProbe.diagnose(
                explicitProotPath = shim.absolutePath,
                termuxPrefix = null,
                explicitTmpDir = tmpDir.absolutePath,
                procStatusFile = statusFile
            )
            assertEquals(ProotSandboxStatus.BLOCKED_SHIM_BYPASS_DETECTED, report.status)
            assertFalse(report.isSandboxOperational)
            assertFalse(report.allowUnsandboxedFallback)
            assertTrue(report.modelAvailabilityIndependent)
        } finally {
            tmpDir.deleteRecursively()
        }
    }

    @Test
    fun `ProotSandboxProbe diagnoses nested ptrace TracerPid conflict independently of model state`() {
        val tmpDir = Files.createTempDirectory("proot_nested_test").toFile()
        try {
            val fakeElfProot = File(tmpDir, "proot")
            fakeElfProot.writeBytes(byteArrayOf(0x7F, 'E'.code.toByte(), 'L'.code.toByte(), 'F'.code.toByte(), 2, 1, 1, 0))
            fakeElfProot.setExecutable(true)

            val ptracedStatus = File(tmpDir, "proc_status_traced")
            ptracedStatus.writeText("Name:\tbash\nState:\tR (running)\nTracerPid:\t14920\n", Charsets.UTF_8)

            val report = ProotSandboxProbe.diagnose(
                explicitProotPath = fakeElfProot.absolutePath,
                termuxPrefix = null,
                explicitTmpDir = tmpDir.absolutePath,
                procStatusFile = ptracedStatus
            )
            assertEquals(ProotSandboxStatus.BLOCKED_NESTED_PTRACE_CONFLICT, report.status)
            assertEquals(14920, report.tracerPid)
            assertFalse(report.isSandboxOperational)
        } finally {
            tmpDir.deleteRecursively()
        }
    }

    @Test
    fun `ProotSandboxProbe detects missing Termux ELF loader and verifies valid ELF proot plus loader`() {
        val tmpDir = Files.createTempDirectory("proot_loader_test").toFile()
        try {
            val prefix = File(tmpDir, "usr")
            val binDir = File(prefix, "bin").apply { mkdirs() }
            val loaderDir = File(prefix, "libexec/proot").apply { mkdirs() }
            val termuxTmp = File(prefix, "tmp").apply { mkdirs() }

            val elfHeader = byteArrayOf(0x7F, 'E'.code.toByte(), 'L'.code.toByte(), 'F'.code.toByte(), 2, 1, 1, 0)
            val prootElf = File(binDir, "proot").apply {
                writeBytes(elfHeader)
                setExecutable(true)
            }
            val cleanProcStatus = File(tmpDir, "proc_status_clean").apply {
                writeText("Name:\tapp_process64\nTracerPid:\t0\n", Charsets.UTF_8)
            }

            // Missing loader -> BLOCKED_LOADER_MISSING_OR_NOEXEC
            val missingLoaderReport = ProotSandboxProbe.diagnose(
                explicitProotPath = prootElf.absolutePath,
                termuxPrefix = prefix.absolutePath,
                procStatusFile = cleanProcStatus
            )
            assertEquals(ProotSandboxStatus.BLOCKED_LOADER_MISSING_OR_NOEXEC, missingLoaderReport.status)

            // Install valid ELF loader -> SANDBOX_READY
            File(loaderDir, "loader").apply {
                writeBytes(elfHeader)
                setExecutable(true)
            }
            val readyReport = ProotSandboxProbe.diagnose(
                explicitProotPath = prootElf.absolutePath,
                termuxPrefix = prefix.absolutePath,
                explicitTmpDir = termuxTmp.absolutePath,
                procStatusFile = cleanProcStatus
            )
            assertEquals(ProotSandboxStatus.SANDBOX_READY, readyReport.status)
            assertTrue(readyReport.isSandboxOperational)
        } finally {
            tmpDir.deleteRecursively()
        }
    }
}
