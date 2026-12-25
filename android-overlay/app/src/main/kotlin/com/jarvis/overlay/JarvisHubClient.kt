package com.jarvis.overlay

import android.net.Uri
import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.ConnectException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.concurrent.TimeUnit

data class ConnectionTestResult(
    val ok: Boolean,
    val statusCode: Int?,
    val message: String,
)

class JarvisHubClient(
    private val baseUrl: String,
    private val token: String,
    private val onEvent: (HubEvent) -> Unit,
) {
    companion object {
        private val testHttpClient = OkHttpClient.Builder()
            .connectTimeout(6, TimeUnit.SECONDS)
            .readTimeout(8, TimeUnit.SECONDS)
            .writeTimeout(8, TimeUnit.SECONDS)
            .build()

        suspend fun testConnection(baseUrl: String, token: String): ConnectionTestResult =
            withContext(Dispatchers.IO) {
                val cleanBase = baseUrl.trim().trimEnd('/')
                if (cleanBase.isEmpty() || (!cleanBase.startsWith("http://") && !cleanBase.startsWith("https://"))) {
                    return@withContext ConnectionTestResult(
                        ok = false,
                        statusCode = null,
                        message = "请先填写有效的 Hub 地址（以 http:// 或 https:// 开头）",
                    )
                }

                val reqBuilder = try {
                    Request.Builder().url("$cleanBase/api/snapshot").get()
                } catch (e: IllegalArgumentException) {
                    return@withContext ConnectionTestResult(
                        ok = false,
                        statusCode = null,
                        message = "地址格式无效：${e.message ?: "请检查 URL"}",
                    )
                }

                val cleanToken = token.trim()
                if (cleanToken.isNotEmpty()) {
                    reqBuilder.header("Authorization", "Bearer $cleanToken")
                }

                try {
                    testHttpClient.newCall(reqBuilder.build()).execute().use { resp ->
                        val bodyText = resp.body?.string().orEmpty()
                        when (resp.code) {
                            200 -> {
                                val summary = runCatching {
                                    val json = JSONObject(bodyText)
                                    val clients = json.optInt("connected_clients", 0)
                                    val goal = if (json.isNull("running_goal")) null else json.optString("running_goal")
                                    if (!goal.isNullOrBlank()) {
                                        "连接成功（在线 $clients，执行中：$goal）"
                                    } else {
                                        "连接成功（在线客户端 $clients，服务就绪）"
                                    }
                                }.getOrDefault("连接成功（HTTP 200）")
                                ConnectionTestResult(ok = true, statusCode = 200, message = summary)
                            }

                            401, 403 -> ConnectionTestResult(
                                ok = false,
                                statusCode = resp.code,
                                message = "令牌错误 (${resp.code})：请核对 .env 中的 JARVIS_MCP_AUTH_TOKEN",
                            )

                            404 -> ConnectionTestResult(
                                ok = false,
                                statusCode = 404,
                                message = "接口不存在 (404)：请确认地址指向 JARVIS Hub 根路径",
                            )

                            else -> ConnectionTestResult(
                                ok = false,
                                statusCode = resp.code,
                                message = "服务器返回异常 (HTTP ${resp.code})",
                            )
                        }
                    }
                } catch (_: UnknownHostException) {
                    ConnectionTestResult(
                        ok = false,
                        statusCode = null,
                        message = "网络不通：无法解析主机名，请确认 Tailscale / 网络已开启",
                    )
                } catch (_: SocketTimeoutException) {
                    ConnectionTestResult(
                        ok = false,
                        statusCode = null,
                        message = "网络不通：连接超时，请检查 VPS 防火墙与 Tailscale 状态",
                    )
                } catch (_: ConnectException) {
                    ConnectionTestResult(
                        ok = false,
                        statusCode = null,
                        message = "网络不通：目标端口拒绝连接，请确认 jarvis 服务已启动",
                    )
                } catch (e: IOException) {
                    ConnectionTestResult(
                        ok = false,
                        statusCode = null,
                        message = "网络不通：${e.message ?: "连接失败"}",
                    )
                }
            }
    }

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
        val old = webSocket
        webSocket = null
        old?.close(1000, "Overlay stopped")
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
        val prev = webSocket
        webSocket = null
        prev?.cancel()

        val reqBuilder = Request.Builder().url(buildWsUrl())
        if (token.isNotBlank()) {
            reqBuilder.header("Authorization", "Bearer $token")
        }
        webSocket = httpClient.newWebSocket(
            reqBuilder.build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    if (closed || this@JarvisHubClient.webSocket !== webSocket) return
                    emit(HubEvent.Connected)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    if (closed || this@JarvisHubClient.webSocket !== webSocket) return
                    HubJsonParser.parseEvent(text)?.let { emit(it) }
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(1000, null)
                    if (closed || this@JarvisHubClient.webSocket !== webSocket) return
                    val msg = if (code == 4401) "令牌错误(4401)" else "连接关闭($code)"
                    emit(HubEvent.Disconnected(msg))
                    if (code != 4401) scheduleReconnect()
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    if (closed || this@JarvisHubClient.webSocket !== webSocket) return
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

    fun selectModel(modelId: String) {
        val clean = modelId.trim()
        if (clean.isEmpty()) return
        val payload = JSONObject()
            .put("type", "select_model")
            .put("model_id", clean)
            .toString()
        val sent = webSocket?.send(payload) ?: false
        if (!sent) {
            postRest("/api/model", JSONObject().put("model_id", clean))
        }
    }

    fun selectCustomOpenRouterModel(rawSlug: String) {
        val clean = rawSlug.trim()
        if (clean.isEmpty()) return
        val payload = JSONObject()
            .put("type", "select_model")
            .put("provider", "openrouter")
            .put("custom_model", clean)
            .toString()
        val sent = webSocket?.send(payload) ?: false
        if (!sent) {
            postRest(
                "/api/model",
                JSONObject().put("provider", "openrouter").put("custom_model", clean),
            )
        }
    }

    fun searchOpenRouterModels(
        query: String,
        visionOnly: Boolean = true,
        limit: Int = 25,
        onResult: (ok: Boolean, items: List<OpenRouterCatalogItem>, message: String) -> Unit,
    ) {
        val cleanBase = baseUrl.trim().trimEnd('/')
        if (cleanBase.isEmpty()) {
            mainHandler.post { onResult(false, emptyList(), "未配置 Hub 地址") }
            return
        }
        val url = "$cleanBase/api/openrouter/models" +
            "?q=${Uri.encode(query.trim())}&vision_only=$visionOnly&limit=$limit"
        val reqBuilder = Request.Builder().url(url).get()
        if (token.isNotBlank()) {
            reqBuilder.header("Authorization", "Bearer $token")
        }
        httpClient.newCall(reqBuilder.build()).enqueue(object : okhttp3.Callback {
            override fun onFailure(call: okhttp3.Call, e: IOException) {
                mainHandler.post { onResult(false, emptyList(), "搜索失败：${e.message ?: "网络异常"}") }
            }

            override fun onResponse(call: okhttp3.Call, response: Response) {
                response.use { resp ->
                    val raw = resp.body?.string().orEmpty()
                    if (resp.code != 200) {
                        val err = runCatching { JSONObject(raw).optString("error", "") }.getOrDefault("")
                        val msg = err.ifBlank { "搜索失败 (HTTP ${resp.code})" }
                        mainHandler.post { onResult(false, emptyList(), msg) }
                        return
                    }
                    val parsed = runCatching {
                        val arr = JSONObject(raw).optJSONArray("models")
                        buildList {
                            if (arr != null) {
                                for (i in 0 until arr.length()) {
                                    val obj = arr.getJSONObject(i)
                                    add(
                                        OpenRouterCatalogItem(
                                            id = obj.optString("id", ""),
                                            name = obj.optString("name", obj.optString("id", "")),
                                            contextLength = obj.optInt("context_length", 0),
                                            supportsVision = obj.optBoolean("supports_vision", true),
                                        )
                                    )
                                }
                            }
                        }
                    }.getOrElse { emptyList() }
                    val msg = if (parsed.isNotEmpty()) {
                        "找到 ${parsed.size} 个 OpenRouter 视觉模型（点选即用）"
                    } else {
                        "未搜到匹配项，可直接输入完整 ID 点「使用」"
                    }
                    mainHandler.post { onResult(true, parsed, msg) }
                }
            }
        })
    }

    fun uploadVoiceAudio(audioFile: File, onResult: (ok: Boolean, message: String) -> Unit) {
        val clean = baseUrl.trim().trimEnd('/')
        if (clean.isEmpty()) {
            audioFile.delete()
            mainHandler.post { onResult(false, "未配置 Hub 地址") }
            return
        }

        val multipart = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart(
                "file",
                audioFile.name,
                audioFile.asRequestBody("audio/mp4".toMediaType()),
            )
            .build()

        val reqBuilder = Request.Builder().url("$clean/api/voice").post(multipart)
        if (token.isNotBlank()) {
            reqBuilder.header("Authorization", "Bearer $token")
        }

        httpClient.newCall(reqBuilder.build()).enqueue(object : okhttp3.Callback {
            override fun onFailure(call: okhttp3.Call, e: IOException) {
                audioFile.delete()
                mainHandler.post { onResult(false, "语音上传失败：${e.message ?: "网络异常"}") }
            }

            override fun onResponse(call: okhttp3.Call, response: Response) {
                response.use { resp ->
                    val raw = resp.body?.string().orEmpty()
                    audioFile.delete()
                    val (ok, msg) = when (resp.code) {
                        200 -> {
                            val text = runCatching { JSONObject(raw).optString("text", "") }.getOrDefault("")
                            true to (if (text.isNotBlank()) "已转写：$text" else "语音已发送")
                        }

                        501 -> false to "服务端未配置语音转写（请用输入法语音键，或在 .env 配置 JARVIS_STT_API_KEY）"
                        401 -> false to "令牌错误 (401)"
                        else -> {
                            val err = runCatching { JSONObject(raw).optString("error", "") }.getOrDefault("")
                            false to (if (err.isNotBlank()) "转写失败：$err" else "转写失败 (HTTP ${resp.code})")
                        }
                    }
                    mainHandler.post { onResult(ok, msg) }
                }
            }
        })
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
