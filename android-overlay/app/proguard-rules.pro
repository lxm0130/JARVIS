# JARVIS Overlay R8 / ProGuard rules
# Minimal rules for OkHttp 4.x, Kotlin Coroutines, and Compose release shrinking.

# OkHttp optional platform / TLS providers not bundled on Android
-dontwarn okhttp3.**
-dontwarn okio.**
-dontwarn javax.annotation.**
-dontwarn org.conscrypt.**
-dontwarn org.bouncycastle.**
-dontwarn org.openjsse.**
-dontwarn kotlin.Unit

# Preserve OkHttp Platform & WebSocket internals used reflectively
-keepnames class okhttp3.internal.publicsuffix.PublicSuffixDatabase
-keepclassmembers class * extends okhttp3.WebSocketListener { *; }

# Keep Kotlin Coroutines exception handler & dispatcher metadata
-keepnames class kotlinx.coroutines.internal.MainDispatcherFactory {}
-keepnames class kotlinx.coroutines.CoroutineExceptionHandler {}
-keepclassmembers class kotlinx.coroutines.** {
    volatile <fields>;
}
