package org.osiris.android.ime.context

import android.Manifest
import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/**
 * A keyboard can't open a file picker or ask for a permission itself. This see-through screen does
 * one of those and closes. What was picked waits on [ContextShelf.shared].
 */
class ContextPickerActivity : ComponentActivity() {

    private val picker = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            val app = applicationContext
            val shelf = ContextShelf.shared
            shelf.loading(ShelfSlot.FILE)
            CoroutineScope(Dispatchers.Main).launch {
                PickedFile.read(app, uri).fold(
                    onSuccess = { shelf.put(ShelfSlot.FILE, listOf(it)) },
                    onFailure = { shelf.failed(ShelfSlot.FILE, "That file wasn't added: ${it.message ?: "it can't be read"}.") }
                )
            }
        }
        finish()
    }

    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        val slot = if (intent.getStringExtra(WANT) == TERMUX) ShelfSlot.WORK else ShelfSlot.SCREENSHOT
        ContextShelf.shared.failed(
            slot,
            if (granted) "Allowed. Tap ${slot.label} again to add it." else "Not allowed, so ${slot.label} stays off."
        )
        finish()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState != null) return // The picker is already open; its result comes here.
        when (intent.getStringExtra(WANT)) {
            FILE -> picker.launch(PickedFile.TYPES)
            SCREENSHOTS -> permission.launch(Manifest.permission.READ_MEDIA_IMAGES)
            TERMUX -> permission.launch(TERMUX_RUN_PERMISSION)
            else -> finish()
        }
    }

    companion object {
        private const val WANT = "want"
        const val FILE = "file"
        const val SCREENSHOTS = "screenshots"
        const val TERMUX = "termux"

        fun open(context: Context, want: String) = context.startActivity(
            Intent(context, ContextPickerActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS)
                .putExtra(WANT, want)
        )
    }
}
