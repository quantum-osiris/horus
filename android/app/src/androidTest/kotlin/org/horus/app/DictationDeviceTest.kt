package org.horus.app

import android.content.Context
import android.content.Intent
import android.speech.RecognitionSupport
import android.speech.RecognitionSupportCallback
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/** The keyboard's microphone button needs an on-device recognizer with this phone's language installed. */
@RunWith(AndroidJUnit4::class)
class DictationDeviceTest {
    @Test fun onDeviceDictationHasThePhonesLanguage() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        assertTrue(SpeechRecognizer.isOnDeviceRecognitionAvailable(context))
        val language = Locale.getDefault().toLanguageTag()
        val done = CountDownLatch(1)
        var installed = emptyList<String>()
        var note = ""
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            val recognizer = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
            recognizer.checkRecognitionSupport(
                Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).putExtra(RecognizerIntent.EXTRA_LANGUAGE, language),
                context.mainExecutor,
                object : RecognitionSupportCallback {
                    override fun onSupportResult(support: RecognitionSupport) {
                        installed = support.installedOnDeviceLanguages
                        note = "pending=${support.pendingOnDeviceLanguages} supported=${support.supportedOnDeviceLanguages.size}"
                        recognizer.destroy(); done.countDown()
                    }
                    override fun onError(error: Int) { note = "error=$error"; recognizer.destroy(); done.countDown() }
                })
        }
        assertTrue(done.await(20, TimeUnit.SECONDS))
        Log.i("HorusPhoneModel", "dictation language=$language installed=$installed $note")
        assertTrue("$language is not installed: $installed $note", language in installed)
    }
}
