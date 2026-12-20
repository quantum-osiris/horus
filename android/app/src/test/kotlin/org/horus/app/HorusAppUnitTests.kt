package org.horus.app

import android.content.SharedPreferences
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.sdk.HorusNodeEndpoint
import org.osiris.android.sdk.SubstrateRoutingMode

class HorusAppUnitTests {

    private class InMemoryPrefs(initial: Map<String, Any?> = emptyMap()) : SharedPreferences {
        private val data = LinkedHashMap<String, Any?>(initial)

        override fun getAll(): MutableMap<String, *> = LinkedHashMap(data)
        override fun getString(key: String?, defValue: String?): String? = (data[key] as? String) ?: defValue
        @Suppress("UNCHECKED_CAST")
        override fun getStringSet(key: String?, defValues: MutableSet<String>?): MutableSet<String>? =
            (data[key] as? MutableSet<String>) ?: defValues
        override fun getInt(key: String?, defValue: Int): Int = (data[key] as? Int) ?: defValue
        override fun getLong(key: String?, defValue: Long): Long = (data[key] as? Long) ?: defValue
        override fun getFloat(key: String?, defValue: Float): Float = (data[key] as? Float) ?: defValue
        override fun getBoolean(key: String?, defValue: Boolean): Boolean = (data[key] as? Boolean) ?: defValue
        override fun contains(key: String?): Boolean = data.containsKey(key)
        override fun edit(): SharedPreferences.Editor = object : SharedPreferences.Editor {
            private val staged = LinkedHashMap<String, Any?>()
            private val removals = HashSet<String>()
            private var clearAll = false

            override fun putString(key: String, value: String?): SharedPreferences.Editor = apply {
                if (value == null) removals.add(key) else staged[key] = value
            }
            override fun putStringSet(key: String, values: MutableSet<String>?): SharedPreferences.Editor = apply {
                staged[key] = values
            }
            override fun putInt(key: String, value: Int): SharedPreferences.Editor = apply { staged[key] = value }
            override fun putLong(key: String, value: Long): SharedPreferences.Editor = apply { staged[key] = value }
            override fun putFloat(key: String, value: Float): SharedPreferences.Editor = apply { staged[key] = value }
            override fun putBoolean(key: String, value: Boolean): SharedPreferences.Editor = apply { staged[key] = value }
            override fun remove(key: String): SharedPreferences.Editor = apply { removals.add(key) }
            override fun clear(): SharedPreferences.Editor = apply { clearAll = true }
            override fun commit(): Boolean { apply(); return true }
            override fun apply() {
                if (clearAll) data.clear()
                for (r in removals) data.remove(r)
                data.putAll(staged)
            }
        }
        override fun registerOnSharedPreferenceChangeListener(l: SharedPreferences.OnSharedPreferenceChangeListener?) = Unit
        override fun unregisterOnSharedPreferenceChangeListener(l: SharedPreferences.OnSharedPreferenceChangeListener?) = Unit
    }

    @Test
    fun `HorusPreferences preserves legacy workstation pairing and queues offline drafts`() {
        val raw = InMemoryPrefs(
            mapOf(
                "host" to "127.0.0.1",
                "port" to 8776,
                "token" to "a".repeat(64),
                "fingerprint" to "f".repeat(64),
            )
        )
        val prefs = HorusPreferences(raw)

        val migratedBeta = prefs.loadBetaEndpoint()
        assertNotNull(migratedBeta)
        assertEquals("127.0.0.1", migratedBeta!!.host)
        assertEquals(8776, migratedBeta.port)
        assertTrue(migratedBeta.paired)
        assertNull(prefs.loadAlphaEndpoint())

        // Saving Alpha endpoint does not overwrite existing paired Beta legacy fallback
        prefs.saveAlphaEndpoint(HorusNodeEndpoint("127.0.0.1", 8775, "b".repeat(48), null))
        assertNotNull(prefs.loadAlphaEndpoint())
        assertEquals(8776, prefs.loadBetaEndpoint()!!.port)

        // Offline draft queue round-trip
        val draft = prefs.enqueueOfflineDraft(
            title = "Implement DreamService",
            objective = "Register HorusAmbientDreamService in AndroidManifest",
            kind = "engineering",
        )
        assertEquals(1, prefs.loadOfflineDrafts().size)
        assertEquals(draft.draftId, prefs.loadOfflineDrafts().single().draftId)
        prefs.removeOfflineDraft(draft.draftId)
        assertTrue(prefs.loadOfflineDrafts().isEmpty())

        // Routing mode persistence
        prefs.routingMode = SubstrateRoutingMode.NODE_ALPHA_LOCAL_ONLY
        assertEquals(SubstrateRoutingMode.NODE_ALPHA_LOCAL_ONLY, prefs.routingMode)
    }

    @Test
    fun `transcriptLineFor detects workspace drift checkpoint prompts and verification receipts`() {
        val driftEvent = Json.parseToJsonElement(
            """{"event_type":"error.structured","payload":{"code":"WORKSPACE_DRIFT","message":"Blocked: repository state changed outside session. Run '/checkpoint' to accept the files as they are."}}"""
        ).jsonObject
        val line = transcriptLineFor(driftEvent)
        assertNotNull(line)
        assertEquals(TranscriptLine.Who.ERROR, line!!.who)
        assertTrue(line.needsCheckpoint)

        val verifyEvent = Json.parseToJsonElement(
            """{"event_type":"verification.completed","payload":{"qca_verdict":"VERIFIED_SUCCESS","verification_note":"All 15 pytest cases passed"}}"""
        ).jsonObject
        val vLine = transcriptLineFor(verifyEvent)
        assertNotNull(vLine)
        assertEquals(TranscriptLine.Who.VERIFY, vLine!!.who)
        assertTrue(vLine.text.contains("VERIFIED_SUCCESS"))
    }
}
