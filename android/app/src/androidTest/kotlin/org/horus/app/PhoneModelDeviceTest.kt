package org.horus.app

import android.content.Context
import android.os.SystemClock
import android.util.Log
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.flow.last
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.osiris.android.ime.ai.BrokerAiRuntime
import org.osiris.android.ime.ai.EnhanceIntent

/** Real inference on the phone. Needs an installed model; without one the tests are skipped, not passed. */
@RunWith(AndroidJUnit4::class)
class PhoneModelDeviceTest {
    private val context = ApplicationProvider.getApplicationContext<Context>()

    private fun model(): String {
        val file = BrokerAiRuntime.loadOrder(context).firstOrNull()
        assumeTrue("No model on this phone", file != null)
        return file!!.name
    }

    @Test fun chatStreamsAnAnswerAndRemembersTheConversation() = runBlocking {
        val file = model()
        val started = SystemClock.elapsedRealtime()
        var first = 0L
        var updates = 0
        val one = phoneReply(context, emptyList(), "My project is called Falcon. Reply with one short sentence.", null, file) {
            if (updates++ == 0) first = SystemClock.elapsedRealtime() - started
        }
        val firstTotal = SystemClock.elapsedRealtime() - started
        val again = SystemClock.elapsedRealtime()
        val turns = listOf(ChatTurn("My project is called Falcon. Reply with one short sentence.", one.answer, one.source))
        val two = phoneReply(context, turns, "What is my project called? One word.", one.route, file) {}
        Log.i("HorusPhoneModel", "source=${two.source} first_token_ms=$first first_answer_ms=$firstTotal " +
            "second_answer_ms=${SystemClock.elapsedRealtime() - again} updates=$updates one=${one.answer} two=${two.answer}")
        assertEquals(PHONE_ROUTE, two.route)
        assertTrue("expected streaming, got $updates updates", updates > 1)
        assertTrue(two.answer, two.answer.contains("Falcon", ignoreCase = true))
    }

    @Test fun keyboardGrammarFixRunsOnTheSameModel() = runBlocking {
        model()
        val fixed = BrokerAiRuntime.getOrCreate(context)
            .streamAutoEnhance("she dont have no idea where the files is", EnhanceIntent.STRICT_GRAMMAR).last()
        Log.i("HorusPhoneModel", "grammar=$fixed")
        assertTrue(fixed, fixed.isNotBlank() && !fixed.contains("dont") && !fixed.contains("files is"))
    }
}
