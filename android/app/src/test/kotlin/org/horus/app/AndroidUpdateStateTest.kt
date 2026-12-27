package org.horus.app

import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AndroidUpdateStateTest {
    private val run = AndroidUpdateState(id = "a".repeat(32), startedAt = 123L, stage = UpdateStage.STARTING)
    private fun AndroidUpdateState.event(value: String) = progress(progressAction, value)

    @Test
    fun `only the private Termux result can finish a build`() {
        val sha = "5".repeat(40)
        val digest = "e".repeat(64)
        val progress = run.event("packages").event("fetch").event("source:$sha").event("sdk")
            .event("gradle").event("task:11:app:compileDebugKotlin").event("verify")
            .event("cli").event("cli-ready:$sha").event("install:$digest")
        assertEquals(sha, progress.revision)
        assertEquals(11, progress.tasks)
        assertEquals(":app:compileDebugKotlin", progress.task)
        assertEquals(digest, progress.digest)
        assertEquals(UpdateStage.INSTALL, progress.stage)
        assertTrue(progress.running)
        assertEquals(progress, progress.event("ready"))
        assertEquals(progress, progress.result(run.progressAction, -1, 0))
        val done = progress.result(run.resultAction, -1, 0)
        assertEquals(UpdateStage.READY, done.stage)
        assertEquals(sha, done.cliRevision)
        assertFalse(done.running)
        assertEquals(done, done.event("gradle"))
        assertEquals(done, done.result(run.resultAction, -1, 1))
    }

    @Test
    fun `CLI stage must match this build and a CLI failure stops the update`() {
        val sha = "b".repeat(40)
        val updating = run.event("source:$sha").event("verify").event("cli")
        assertEquals(UpdateStage.CLI, updating.stage)
        assertEquals(6, updating.stage.step)
        assertEquals(updating, updating.event("cli-ready:" + "c".repeat(40)))
        assertEquals(updating, updating.event("gradle"))
        val failed = updating.result(run.resultAction, -1, 70)
        assertEquals(UpdateStage.FAILED, failed.stage)
        assertTrue(failed.error.contains("CLI"))
        assertTrue(failed.cliRevision.isEmpty())
        assertEquals(failed, failed.event("install:" + "f".repeat(64)))
    }

    @Test
    fun `installer failure preserves the CLI result and verified digest for retry`() {
        val sha = "1".repeat(40)
        val digest = "e".repeat(64)
        val installing = run.event("source:$sha").event("cli").event("cli-ready:$sha").event("install:$digest")
        assertEquals(7, installing.stage.step)
        assertTrue(installing.running)
        val failure = installing.result(run.resultAction, -1, 71)
        assertEquals(UpdateStage.FAILED, failure.stage)
        assertEquals(sha, failure.cliRevision)
        assertEquals(digest, failure.digest)
        assertTrue(failure.error.contains("installer"))
    }

    @Test
    fun `another session and idle callbacks are ignored`() {
        val old = run.copy(id = "b".repeat(32))
        assertEquals(run, run.progress(old.progressAction, "gradle"))
        assertEquals(run, run.result(old.resultAction, -1, 0))
        val idle = AndroidUpdateState()
        assertEquals(idle, idle.event("fetch"))
        assertEquals(idle, idle.result(idle.resultAction, -1, 0))
    }

    @Test
    fun `only bounded progress fields are accepted`() {
        for (event in listOf(
            "install:bad", "source:${"a".repeat(40)}\n", "install:${"f".repeat(64)}'", "ready", "exit:0",
            "task:0:app:bad", "task:99999999999:app", "task:1:app:build\nprivate text", "task:1:" + "a".repeat(181),
        )) assertEquals(event, run, run.event(event))
    }

    @Test
    fun `out of order events cannot move the build back`() {
        val compiling = run.event("task:22:app:compileDebugKotlin")
        assertEquals(compiling, compiling.event("task:10:app:preBuild"))
        assertEquals(compiling, compiling.event("fetch"))
        val verify = compiling.event("verify")
        assertEquals(verify, verify.event("task:23:app:packageDebug"))
    }

    @Test
    fun `missing status or a failed command never reports success`() {
        val building = run.event("gradle")
        for ((err, code) in listOf(null to 0, -1 to null, 0 to 0, 1 to 0, -1 to 1, -1 to 137)) {
            val failed = building.result(run.resultAction, err, code)
            assertEquals(UpdateStage.FAILED, failed.stage)
            assertFalse(failed.running)
            assertTrue(failed.error.isNotBlank())
            assertEquals(failed, failed.event("install:" + "a".repeat(64)))
        }
        assertTrue(run.result(run.resultAction, -1, 127).error.contains("CLI"))
        assertTrue(run.result(run.resultAction, 1, null).error.contains("allow-external-apps"))
    }

    @Test
    fun `a resumed build still accepts the original callback when a broadcast is lost`() {
        val fetching = run.event("fetch")
        val restored = Json.decodeFromString<AndroidUpdateState>(Json.encodeToString(fetching))
        assertEquals(fetching, restored)
        assertTrue(restored.timeoutMs > run.timeoutMs)
        assertEquals(UpdateStage.READY, restored.result(run.resultAction, -1, 0).stage)
    }
}
