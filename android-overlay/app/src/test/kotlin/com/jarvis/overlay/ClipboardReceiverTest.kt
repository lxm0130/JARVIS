package com.jarvis.overlay

import java.util.Base64
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ClipboardReceiverTest {
    private fun encode(text: String) = Base64.getUrlEncoder().encodeToString(text.toByteArray())

    @Test fun unicodeAndSpacesArePreserved() {
        for (text in listOf("你好，世界 123！", "Jarvis %s 🐱", "🧪".repeat(500))) {
            assertEquals(text, decodeClip(encode(text)))
        }
    }

    @Test fun malformedOrOversizedPayloadsAreRejected() {
        for (value in listOf(null, "", "**", "_w==", encode("a\nb"), encode("x".repeat(501)), "A".repeat(2669))) {
            assertNull(decodeClip(value))
        }
    }
}
