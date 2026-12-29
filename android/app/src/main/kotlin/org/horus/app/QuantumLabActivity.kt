package org.horus.app

import android.annotation.SuppressLint
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.Toast
import java.io.IOException

/** Local lab and device approval. No downloaded page can use the Android bridge. */
class QuantumLabActivity : Activity() {
    companion object {
        private const val ORIGIN = "https://lab.horus.invalid/"
        private const val ACCOUNT = "open_account"
        private const val BRIDGE = "HorusTransfer"

        fun open(context: Context, account: Boolean = false) {
            context.startActivity(Intent(context, QuantumLabActivity::class.java).putExtra(ACCOUNT, account))
        }
    }

    private var web: WebView? = null

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        val html = try {
            assets.open("quantum-lab/index.html").bufferedReader().use { it.readText() }
        } catch (_: IOException) {
            Toast.makeText(this, "Unable to open the bundled Quantum Agent Lab.", Toast.LENGTH_LONG).show()
            finish()
            return
        }
        val account = intent.getBooleanExtra(ACCOUNT, false)
        val container = FrameLayout(this)
        container.setOnApplyWindowInsetsListener { view, insets ->
            val edge = insets.getInsets(
                WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime(),
            )
            view.setPadding(edge.left, edge.top, edge.right, edge.bottom)
            WindowInsets.CONSUMED
        }
        val page = WebView(this)
        web = page
        page.isSaveEnabled = false
        page.importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        page.settings.apply {
            allowFileAccess = false
            allowContentAccess = false
            cacheMode = WebSettings.LOAD_NO_CACHE
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            javaScriptEnabled = true
        }
        // Needed for the explicit "Disconnect Nexus" confirmation in the lab.
        page.webChromeClient = WebChromeClient()
        page.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean = true

            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                if (QuantumLabPolicy.request(request.url.toString(), request.method, request.isForMainFrame)) return null
                return WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden", emptyMap(), null)
            }

            private var initial = true
            override fun onPageFinished(view: WebView, url: String) {
                if (initial && account) view.evaluateJavascript("location.hash='account'", null)
                initial = false
            }
        }
        page.addJavascriptInterface(LabBridge(), BRIDGE)
        container.addView(page)
        setContentView(container)
        page.loadDataWithBaseURL(if (account) "${ORIGIN}#account" else ORIGIN, html, "text/html", "UTF-8", null)
    }

    private inner class LabBridge {
        @JavascriptInterface
        fun approve(url: String?) {
            if (url == null || !QuantumLabPolicy.approval(url)) return
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                try {
                    // Passwords and MFA stay in the system browser. Keep the same pending session on return.
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE))
                } catch (_: ActivityNotFoundException) {
                    browserUnavailable()
                } catch (_: SecurityException) {
                    browserUnavailable()
                }
            }
        }

        private fun browserUnavailable() {
            Toast.makeText(this@QuantumLabActivity, "A browser is required for Nexus sign-in.", Toast.LENGTH_LONG).show()
        }

        @JavascriptInterface
        fun send(source: String?) {
            if (source == null || !QuantumLabPolicy.draft(source)) return
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                startActivity(
                    Intent(this@QuantumLabActivity, MainActivity::class.java)
                        .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                        .putExtra("horus_target_tab", HorusModeTab.IDE.id)
                        .putExtra(Intent.EXTRA_TEXT, source),
                )
                finish()
            }
        }
    }

    override fun onPause() {
        web?.onPause()
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        web?.onResume()
    }

    override fun onDestroy() {
        web?.let {
            it.removeJavascriptInterface(BRIDGE)
            (it.parent as? FrameLayout)?.removeView(it)
            it.destroy()
        }
        web = null
        super.onDestroy()
    }
}
