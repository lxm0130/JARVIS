package com.jarvis.overlay

import org.json.JSONArray
import org.json.JSONObject

data class ChatMessage(
    val id: String,
    val role: String,
    val text: String,
    val source: String,
    val kind: String,
    val timestamp: String,
)

data class ApprovalItem(
    val approvalId: String,
    val action: String,
    val argsJson: String,
    val reason: String,
    val status: String,
)

data class ModelProfileInfo(
    val id: String,
    val label: String,
    val provider: String,
    val backend: String,
    val model: String,
    val available: Boolean,
    val unavailableReason: String,
)

data class OpenRouterCatalogItem(
    val id: String,
    val name: String,
    val contextLength: Int,
    val supportsVision: Boolean,
)

sealed class HubEvent {
    data object Connected : HubEvent()
    data class Disconnected(val reason: String) : HubEvent()
    data class Snapshot(
        val runningGoal: String?,
        val messages: List<ChatMessage>,
        val pendingApprovals: List<ApprovalItem>,
        val activeModelId: String = "",
        val availableModels: List<ModelProfileInfo> = emptyList(),
    ) : HubEvent()

    data class MessageReceived(val message: ChatMessage) : HubEvent()
    data class ApprovalRequired(val item: ApprovalItem) : HubEvent()
    data class ApprovalResolved(val item: ApprovalItem) : HubEvent()
    data class StatusChanged(val runningGoal: String?, val abortRequested: Boolean) : HubEvent()
    data class CaptureVisibility(val hidden: Boolean) : HubEvent()
    data class ModelChanged(
        val activeModelId: String,
        val availableModels: List<ModelProfileInfo>? = null,
    ) : HubEvent()
}

object HubJsonParser {
    fun parseMessage(obj: JSONObject): ChatMessage = ChatMessage(
        id = obj.optString("id", ""),
        role = obj.optString("role", "system"),
        text = obj.optString("text", ""),
        source = obj.optString("source", "text"),
        kind = obj.optString("kind", "message"),
        timestamp = obj.optString("timestamp", ""),
    )

    fun parseApproval(obj: JSONObject): ApprovalItem = ApprovalItem(
        approvalId = obj.optString("approval_id", ""),
        action = obj.optString("action", ""),
        argsJson = obj.optJSONObject("args")?.toString() ?: "{}",
        reason = obj.optString("reason", ""),
        status = obj.optString("status", "pending"),
    )

    fun parseModelProfile(obj: JSONObject): ModelProfileInfo = ModelProfileInfo(
        id = obj.optString("id", ""),
        label = obj.optString("label", obj.optString("id", "")),
        provider = obj.optString("provider", ""),
        backend = obj.optString("backend", ""),
        model = obj.optString("model", ""),
        available = obj.optBoolean("available", true),
        unavailableReason = obj.optString("unavailable_reason", ""),
    )

    fun parseEvent(raw: String): HubEvent? {
        return try {
            val root = JSONObject(raw)
            val type = root.optString("type", "")
            val data = root.optJSONObject("data") ?: return null
            when (type) {
                "snapshot" -> {
                    val msgs = mutableListOf<ChatMessage>()
                    val msgArr: JSONArray = data.optJSONArray("messages") ?: JSONArray()
                    for (i in 0 until msgArr.length()) {
                        msgs.add(parseMessage(msgArr.getJSONObject(i)))
                    }
                    val apprs = mutableListOf<ApprovalItem>()
                    val apprArr: JSONArray = data.optJSONArray("pending_approvals") ?: JSONArray()
                    for (i in 0 until apprArr.length()) {
                        apprs.add(parseApproval(apprArr.getJSONObject(i)))
                    }
                    val models = mutableListOf<ModelProfileInfo>()
                    val modelArr: JSONArray = data.optJSONArray("available_models") ?: JSONArray()
                    for (i in 0 until modelArr.length()) {
                        models.add(parseModelProfile(modelArr.getJSONObject(i)))
                    }
                    val goal = if (data.isNull("running_goal")) null else data.optString("running_goal")
                    val activeModelId = data.optString("active_model_id", "")
                    HubEvent.Snapshot(goal, msgs, apprs, activeModelId, models)
                }

                "message" -> HubEvent.MessageReceived(parseMessage(data))
                "approval_required" -> HubEvent.ApprovalRequired(parseApproval(data))
                "approval_resolved" -> HubEvent.ApprovalResolved(parseApproval(data))
                "status" -> {
                    val goal = if (data.isNull("running_goal")) null else data.optString("running_goal")
                    HubEvent.StatusChanged(goal, data.optBoolean("abort_requested", false))
                }

                "capture_visibility" -> HubEvent.CaptureVisibility(data.optBoolean("hidden", false))
                "model_changed" -> {
                    val modelArr = data.optJSONArray("available_models")
                    val models: List<ModelProfileInfo>? = if (modelArr != null) {
                        buildList<ModelProfileInfo> {
                            for (i in 0 until modelArr.length()) {
                                add(parseModelProfile(modelArr.getJSONObject(i)))
                            }
                        }
                    } else {
                        null
                    }
                    HubEvent.ModelChanged(data.optString("active_model_id", ""), models)
                }
                else -> null
            }
        } catch (_: Exception) {
            null
        }
    }
}
