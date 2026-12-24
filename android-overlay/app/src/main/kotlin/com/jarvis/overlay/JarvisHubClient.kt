package com.jarvis.overlay

import android.net.Uri
import android.os.Handler
import android.os.Looper
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

class JarvisHubClient(
    private val baseUrl: String,
    private val token: String,
    private val onEvent: (HubEvent) -> Unit,
) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private val httpClient = OkHttpClient.Builder()
        .pingInterval(20, TimeUnit.SECONDS)
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    @Volatile
    private var webSocket: WebSocket? = null

    @Volatile
    private var closed = false

    private val reconnectRunnable = Runnable {
        if (!closed) openWebSocket()
    }

    fun start() {
        closed = false
        openWebSocket()
    }

    fun stop() {
        closed = true
        mainHandler.removeCallbacks(reconnectRunnable)
        webSocket?.close(1000, "Overlay stopped")
        webSocket = null
        httpClient.dispatcher.executorService.shutdown()
    }

    private fun buildWsUrl(): String {
        val clean = baseUrl.trim().trimEnd('/')
        val wsBase = when {
            clean.startsWith("https://") -> "wss://" + clean.removePrefix("https://")
            clean.startsWith("http://") -> "ws://" + clean.removePrefix("http://")
            else -> "ws://$clean"
        }
        return if (token.isNotBlank()) {
            "$wsBase/ws?token=${Uri.encode(token)}"
        } else {
            "$wsBase/ws"
        }
    }

    private fun emit(event: HubEvent) {
        mainHandler.post { onEvent(event) }
    }

    private fun scheduleReconnect() {
        if (closed) return
        mainHandler.removeCallbacks(reconnectRunnable)
        mainHandler.postDelayed(reconnectRunnable, 2500L)
    }

    private fun openWebSocket() {
        if (closed || baseUrl.isBlank()) return
        val reqBuilder = Request.Builder().url(buildWsUrl())
        if (token.isNotBlank()) {
            reqBuilder.header("Authorization", "Bearer $token")
        }
        webSocket = httpClient.newWebSocket(
            reqBuilder.build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    emit(HubEvent.Connected)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    HubJsonParser.parseEvent(text)?.let { emit(it) }
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(1000, null)
                    emit(HubEvent.Disconnected(if (code == 4401) "令牌错误" else "连接关闭"))
                    if (code != 4401) scheduleReconnect()
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    val code = response?.code
                    val msg = if (code == 401) "令牌未验证(401)" else (t.message ?: "重连中...")
                    emit(HubEvent.Disconnected(msg))
                    if (code != 401) scheduleReconnect()
                }
            }
        )
    }

    fun sendUserMessage(text: String, source: String = "text") {
        val clean = text.trim()
        if (clean.isEmpty()) return
        val payload = JSONObject()
            .put("type", "user_message")
            .put("text", clean)
            .put("source", source)
            .toString()
        val sent = webSocket?.send(payload) ?: false
        if (!sent) {
            postRest("/api/messages", JSONObject().put("text", clean).put("source", source))
        }
    }

    fun sendApproval(approvalId: String, approved: Boolean) {
        val payload = JSONObject()
            .put("type", "approval")
            .put("approval_id", approvalId)
            .put("approved", approved)
            .toString()
        val sent = webSocket?.send(payload) ?: false
        if (!sent) {
            postRest("/api/approvals/${Uri.encode(approvalId)}", JSONObject().put("approved", approved))
        }
    }

    fun sendAbort() {
        val payload = JSONObject().put("type", "abort").toString()
        val sent = webSocket?.send(payload) ?: false
        if (!sent) {
            postRest("/api/abort", JSONObject())
        }
    }

    private fun postRest(path: String, json: JSONObject) {
        val clean = baseUrl.trim().trimEnd('/')
        if (clean.isEmpty()) return
        val body = json.toString().toRequestBody("application/json; charset=utf-8".toMediaType())
        val reqBuilder = Request.Builder().url("$clean$path").post(body)
        if (token.isNotBlank()) {
            reqBuilder.header("Authorization", "Bearer $token")
        }
        httpClient.newCall(reqBuilder.build()).enqueue(object : okhttp3.Callback {
            override fun onFailure(call: okhttp3.Call, e: IOException) = Unit
            override fun onResponse(call: okhttp3.Call, response: Response) {
                response.close()
            }
        })
    }
}
