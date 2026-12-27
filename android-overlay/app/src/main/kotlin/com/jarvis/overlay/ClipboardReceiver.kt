package com.jarvis.overlay

import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.PersistableBundle
import java.nio.ByteBuffer
import java.util.Base64

/** Private one-way UTF-8 bridge. Never inspect the previous clip or send keystrokes. */
class ClipboardReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (!isOrderedBroadcast || intent.action != "com.jarvis.overlay.WRITE_CLIP") return
        val text = decodeClip(intent.getStringExtra("payload")) ?: return
        val clip = ClipData.newPlainText("JARVIS", text)
        clip.description.extras = PersistableBundle().apply {
            val key = if (Build.VERSION.SDK_INT >= 33) ClipDescription.EXTRA_IS_SENSITIVE
                      else "android.content.extra.IS_SENSITIVE"
            putBoolean(key, true)
        }
        try {
            val manager = context.getSystemService(ClipboardManager::class.java) ?: return
            manager.setPrimaryClip(clip)
            resultCode = 2052
        } catch (_: RuntimeException) {
            // Fail closed: the caller must never paste an unacknowledged clip.
        }
    }
}

internal fun decodeClip(encoded: String?): String? {
    if (encoded == null || encoded.length !in 1..2668) return null
    return runCatching {
        val raw = Base64.getUrlDecoder().decode(encoded)
        Charsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(raw)).toString()
    }.getOrNull()?.takeIf {
        it.isNotEmpty() && it.codePointCount(0, it.length) <= 500 && it.none { ch -> ch.isISOControl() }
    }
}
