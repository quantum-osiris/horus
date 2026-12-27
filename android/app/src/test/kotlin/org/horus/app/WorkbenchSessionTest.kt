package org.horus.app

import java.io.File
import java.util.concurrent.Executors
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.horus.dnalang.Engine
import org.horus.dnalang.ExperimentStore
import org.horus.dnalang.Host
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class WorkbenchSessionTest {
    @get:Rule val folder = TemporaryFolder()
    private val threads = Executors.newFixedThreadPool(2).asCoroutineDispatcher()
    private val main = Executors.newSingleThreadExecutor().asCoroutineDispatcher()
    private lateinit var scope: CoroutineScope
    private lateinit var session: WorkbenchSession

    private fun starter(id: String) = HorusQuantumEngine.STARTER_CIRCUITS.first { it.id == id }.source

    @Before fun open() {
        scope = CoroutineScope(main)
        session = WorkbenchSession(scope, ExperimentStore(File(folder.root, "experiments")), Host("test", "test"), threads, starter("BellPhiPlus"), "bell.dna")
    }

    @After fun close() {
        scope.cancel()
        main.close()
        threads.close()
    }

    private fun await(what: (WorkbenchState) -> Boolean): WorkbenchState = runBlocking { withTimeout(20_000) { session.state.first(what) } }
    private fun idle() = await { it.busy == null && it.current != null }

    @Test fun `a run is saved, reproduced and opened again`() {
        idle()
        session.run()
        val s = await { it.run != null && it.busy == null }
        assertEquals("IDEAL SIM", s.run!!.tier)
        assertEquals(mapOf("00" to 537, "11" to 463), s.run!!.counts)
        val id = s.run!!.recordId!!
        assertEquals(listOf(id), s.records.map { it.id })

        session.rerun(id)
        val again = await { it.records.size == 2 && it.busy == null }
        assertTrue(again.notice!!.text, again.notice!!.text.startsWith("Reproduced"))
        assertEquals("the answer belongs to the record that was pressed", id, again.notice!!.record)
        session.check(id)
        assertEquals(false, await { it.busy == null && "unchanged" in it.notice?.text.orEmpty() }.notice!!.error)

        session.load("organism Other {", "x.dna")
        session.setForm(WorkbenchForm(shots = "5"))
        session.openRecord(id)
        val opened = await { it.busy == null && it.fileName == "bell.dna" }
        assertEquals(starter("BellPhiPlus"), opened.source)
        assertEquals("1000", opened.form.shots)
        assertEquals(Engine.STATEVECTOR, opened.form.engine)

        val file = File(folder.root, "experiments/$id.json")
        file.writeText(file.readText().replace("537", "538"))
        session.check(id)
        assertTrue(await { it.busy == null && it.notice?.error == true }.notice!!.text.isNotEmpty())
    }

    @Test fun `noise changes the label, and wrong fields stop the run instead of being corrected`() {
        idle()
        session.setForm(WorkbenchForm(noisy = true))
        session.run()
        assertEquals("NOISY SIM", await { it.run != null && it.busy == null }.run!!.tier)
        val before = session.state.value.run
        for ((form, why) in listOf(
            WorkbenchForm(shots = "1e3") to "Shots", WorkbenchForm(shots = "0") to "Shots", WorkbenchForm(seed = "") to "Seed",
            WorkbenchForm(seed = "-1") to "Seed", WorkbenchForm(noisy = true, twoQubit = "2") to "two-qubit",
        )) {
            session.say("")
            session.setForm(form)
            session.run()
            val s = await { it.busy == null && it.notice?.error == true }
            assertTrue("${s.notice} for $form", why.lowercase() in s.notice!!.text.lowercase())
            assertEquals("no new result for $form", before, s.run)
        }
    }

    @Test fun `errors carry their line and nothing runs`() {
        session.load("organism T {\n  gene g() on q {\n    flip q;\n  }\n}", "t.dna")
        val d = await { it.current?.compiled == null && it.current != null }.current!!.diagnostics.single()
        assertEquals(3, d.line)
        session.run()
        val s = await { it.busy == null && it.notice != null }
        assertTrue(s.notice!!.text, s.notice!!.text.startsWith("Line 3:"))
        assertNull(s.run)
        assertTrue(s.records.isEmpty())
    }

    @Test fun `circuits that depend on measured bits run, and say that they were not saved`() {
        session.load(starter("LaflammePerfect513"), "l.qasm")
        idle()
        session.run()
        val s = await { it.run != null && it.busy == null }
        assertEquals(mapOf("000000" to 1000), s.run!!.counts)
        assertNull(s.run!!.recordId)
        assertNotNull(s.run!!.notSaved)
        session.setForm(WorkbenchForm(noisy = true))
        session.run()
        assertTrue(await { it.busy == null && it.notice != null }.notice!!.error)
    }

    @Test fun `every starter compiles and runs`() {
        for (t in HorusQuantumEngine.STARTER_CIRCUITS) {
            session.load(t.source, t.id)
            val c = idle().current!!
            assertTrue(t.id, c.compiled != null || c.dynamic != null)
            assertEquals(t.id, t.qubits, c.compiled?.circuit?.numQubits ?: c.dynamic!!.numQubits)
            session.run()
            val s = await { it.busy == null && it.run?.source == t.source }
            assertNull("${t.id}: ${s.notice}", s.notice)
            // Every bit of a saved circuit is measured; the surface patch reads two of its sixteen.
            assertEquals(t.id, c.compiled != null && t.id != "SurfacePatch16Q_Capsule", s.run!!.recordId != null)
        }
    }

    @Test fun `a long run stops when asked and leaves nothing behind`() {
        val n = 20
        val wide = "lang dna 0.5; organism W { gene a() on q { rx(0.3) q; } gene b() on p, q { bond p, q; ry(0.2) q; } gene m() on q { cleave q -> c; } genome { " +
            (0 until n).joinToString(" ") { "a() @ [$it];" } + (0 until 40).joinToString("") { _ -> (1 until n).joinToString(" ") { "b() @ [${it - 1}, $it];" } } +
            (0 until n).joinToString(" ") { "m() @ [$it];" } + " } }"
        session.load(wide, "w.dna")
        idle()
        session.run()
        await { it.busy != null }
        session.stop()
        val s = await { it.busy == null }
        assertTrue(s.notice!!.text.startsWith("Stopped"))
        Thread.sleep(300)
        assertNull(session.state.value.run)
        assertTrue(File(folder.root, "experiments").listFiles().orEmpty().isEmpty())
    }
}
