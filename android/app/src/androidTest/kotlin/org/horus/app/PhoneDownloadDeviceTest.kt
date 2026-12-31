package org.horus.app

import android.content.Context
import android.util.Log
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/** Starts a real download, watches it make progress, then cancels it. Needs Wi-Fi. */
@RunWith(AndroidJUnit4::class)
class PhoneDownloadDeviceTest {
    @Test fun downloadMakesProgressAndCancelLeavesNothing() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val model = phoneCatalog.firstOrNull { it.file !in PhoneModels.installed(context) }
        assumeTrue("Every listed model is installed", model != null)
        val part = File(context.getExternalFilesDir("models"), model!!.file + ".part")
        PhoneModels.download(context, model)
        try {
            var last: DownloadState = DownloadState.None
            for (tick in 1..40) {
                last = PhoneModels.poll(context, model) {}
                Log.i("HorusPhoneModel", "download $last")
                assertTrue("poll ended the download: $last", last is DownloadState.Running)
                if ((last as DownloadState.Running).done > 1_000_000) break
                Thread.sleep(500)
            }
            assertTrue("no progress: $last", (last as DownloadState.Running).done > 1_000_000)
            assertFalse("a partial file must not be offered as a model", model.file in PhoneModels.installed(context))
        } finally {
            PhoneModels.cancel(context, model)
        }
        assertEquals(DownloadState.None, PhoneModels.poll(context, model) {})
        assertFalse(part.exists())
    }
}
