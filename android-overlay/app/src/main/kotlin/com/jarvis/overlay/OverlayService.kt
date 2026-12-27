package com.jarvis.overlay

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.media.MediaRecorder
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import java.io.File
import java.util.Locale
import kotlin.math.abs

class OverlayService : Service() {

    companion object {
        const val ACTION_START = "com.jarvis.overlay.START"
        const val ACTION_STOP = "com.jarvis.overlay.STOP"
        private const val CHANNEL_ID = "jarvis_overlay_channel"
        private const val NOTIFICATION_ID = 1001

        @Volatile
        var isRunning: Boolean = false
            private set
    }

    private lateinit var windowManager: WindowManager
    private lateinit var rootContainer: FrameLayout
    private lateinit var collapsedPill: LinearLayout
    private lateinit var expandedSheet: LinearLayout
    private lateinit var layoutParams: WindowManager.LayoutParams

    private lateinit var pillDot: View
    private lateinit var pillLabel: TextView
    private lateinit var headerDot: View
    private lateinit var headerStatus: TextView
    private lateinit var ttsToggleBtn: TextView
    private lateinit var modelChipBtn: TextView
    private lateinit var modelPickerScroll: ScrollView
    private lateinit var modelPickerContainer: LinearLayout
    private lateinit var messagesScroll: ScrollView
    private lateinit var messagesContainer: LinearLayout
    private lateinit var approvalsContainer: LinearLayout
    private lateinit var inputEdit: EditText
    private lateinit var micBtn: TextView

    private var hubClient: JarvisHubClient? = null
    private var speechRecognizer: SpeechRecognizer? = null
    private var mediaRecorder: MediaRecorder? = null
    private var voiceRecordingFile: File? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var ttsEnabled = false

    private var isExpanded = false
    private var isRecording = false
    private var isConnected = false
    private var runningGoal: String? = null
    private var localHub = false

    private val renderedMsgIds = HashSet<String>()
    private val approvals = ApprovalQueue()
    private var availableModels: List<ModelProfileInfo> = emptyList()
    private var activeModelId: String = ""
    private var isModelPickerOpen: Boolean = false
    private var orInputDraft: String = ""
    private var orSearchStatus: String = ""
    private var orSearchResults: List<OpenRouterCatalogItem> = emptyList()

    private var savedPillX = 24
    private var savedPillY = 260

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        isRunning = true
        windowManager = getSystemService(Context.WINDOW_SERVICE) as WindowManager

        createNotificationChannel()
        val notification = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }

        val cfg = OverlayPrefs.load(this)
        ttsEnabled = cfg.ttsEnabled
        initTts()
        initOverlayViews()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopSelf()
                return START_NOT_STICKY
            }

            ACTION_START, null -> {
                val cfg = OverlayPrefs.load(this)
                ttsEnabled = cfg.ttsEnabled
                updateTtsButton()
                hubClient?.stop()
                hubClient = null
                connectHub(cfg)
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        isRunning = false
        hubClient?.stop()
        hubClient = null
        releaseMediaRecorder(deleteFile = true)
        speechRecognizer?.destroy()
        speechRecognizer = null
        tts?.stop()
        tts?.shutdown()
        tts = null
        if (::rootContainer.isInitialized) {
            runCatching { windowManager.removeView(rootContainer) }
        }
        super.onDestroy()
    }

    private fun initTts() {
        tts = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.language = Locale.SIMPLIFIED_CHINESE
                ttsReady = true
            }
        }
    }

    private fun speakIfEnabled(text: String) {
        if (!ttsEnabled || !ttsReady || text.isBlank()) return
        tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "jarvis_reply")
    }

    private fun connectHub(cfg: OverlayConfig) {
        localHub = cfg.baseUrl.trimEnd('/') == PHONE
        isConnected = false
        approvals.disconnect()
        renderApprovals()
        if (cfg.baseUrl.isBlank()) {
            updateConnectionUi(false, "未配置地址")
            return
        }
        updateConnectionUi(false, "连接中...")
        lateinit var client: JarvisHubClient
        client = JarvisHubClient(cfg.baseUrl, cfg.token) { event ->
            if (hubClient !== client) return@JarvisHubClient
            handleHubEvent(event)
        }
        hubClient = client
        client.start()
    }

    private fun handleHubEvent(event: HubEvent) {
        when (event) {
            is HubEvent.Connected -> {
                isConnected = true
                updateConnectionUi(true, runningGoal?.let { "执行中：$it" } ?: "已连接")
            }

            is HubEvent.Disconnected -> {
                isConnected = false
                approvals.disconnect()
                renderApprovals()
                updateConnectionUi(false, event.reason)
            }

            is HubEvent.Snapshot -> {
                isConnected = true
                runningGoal = event.runningGoal
                availableModels = event.availableModels
                activeModelId = event.activeModelId
                updateModelSelectorUi()
                messagesContainer.removeAllViews()
                renderedMsgIds.clear()
                event.messages.takeLast(30).forEach { addMessageView(it, speak = false) }
                approvals.snapshot(event.pendingApprovals)
                renderApprovals()
                updateConnectionUi(true, runningGoal?.let { "执行中：$it" } ?: "已连接 · 等待指令")
                if (approvals.cards.isNotEmpty() && !isExpanded) {
                    setExpanded(true)
                }
            }

            is HubEvent.ModelChanged -> {
                if (event.availableModels != null) {
                    availableModels = event.availableModels
                }
                activeModelId = event.activeModelId
                isModelPickerOpen = false
                updateModelSelectorUi()
            }

            is HubEvent.MessageReceived -> {
                addMessageView(event.message, speak = true)
            }

            is HubEvent.ApprovalRequired -> {
                approvals.add(event.item)
                renderApprovals()
                updateStatusDotColor()
                if (approvals.cards.isNotEmpty() && !isExpanded) setExpanded(true)
            }

            is HubEvent.ApprovalResolved -> {
                val wasPending = approvals.resolve(event.item.approvalId)
                renderApprovals()
                updateStatusDotColor()
                if (wasPending && event.item.status == "approved" && approvals.cards.isEmpty() && isExpanded) {
                    setExpanded(false)
                }
            }

            is HubEvent.StatusChanged -> {
                // The local driver honours the focused window, not the Activity
                // behind a sheet. Give focus back before the first visual step.
                if (localHub && runningGoal == null && event.runningGoal != null &&
                    isExpanded && approvals.cards.isEmpty() && inputEdit.text.isNullOrBlank()
                ) {
                    setExpanded(false)
                }
                runningGoal = event.runningGoal
                updateConnectionUi(
                    isConnected,
                    runningGoal?.let { "执行中：$it" } ?: "已连接 · 等待指令"
                )
            }

            is HubEvent.CaptureVisibility -> {
                // Stealth hide during screenshot capture so VLM sees unobstructed underlying UI
                rootContainer.visibility = if (event.hidden) View.INVISIBLE else View.VISIBLE
                rootContainer.alpha = if (event.hidden) 0f else 1f
            }
        }
    }

    private fun dp(value: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value.toFloat(), resources.displayMetrics).toInt()

    private fun roundedBg(colorHex: String, radiusDp: Int, strokeHex: String? = null, strokeDp: Int = 1): GradientDrawable {
        return GradientDrawable().apply {
            setColor(Color.parseColor(colorHex))
            cornerRadius = dp(radiusDp).toFloat()
            if (strokeHex != null) {
                setStroke(dp(strokeDp), Color.parseColor(strokeHex))
            }
        }
    }

    private fun initOverlayViews() {
        rootContainer = FrameLayout(this)

        collapsedPill = buildCollapsedPill()
        expandedSheet = buildExpandedSheet().apply { visibility = View.GONE }

        rootContainer.addView(collapsedPill)
        rootContainer.addView(expandedSheet)

        layoutParams = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = savedPillX
            y = savedPillY
            softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE
        }

        windowManager.addView(rootContainer, layoutParams)
    }

    private fun buildCollapsedPill(): LinearLayout {
        val pill = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = roundedBg("#F214121D", 24, "#997E6B90", 1)
            setPadding(dp(12), dp(8), dp(14), dp(8))
            elevation = dp(8).toFloat()
        }

        pillDot = View(this).apply {
            background = roundedBg("#F59E0B", 5)
        }
        listOf(6, 14, 20, 10, 15).forEachIndexed { i, h ->
            pill.addView(View(this).apply {
                background = roundedBg(if (i < 3) "#FFC5A5" else "#C0A9FF", 3)
            }, LinearLayout.LayoutParams(dp(3), dp(h)).apply { marginEnd = dp(2) })
        }

        pillLabel = TextView(this).apply {
            text = "JARVIS"
            setTextColor(Color.parseColor("#EEF2FF"))
            textSize = 13f
            typeface = Typeface.DEFAULT_BOLD
        }
        pillLabel.letterSpacing = .12f
        pill.addView(pillLabel, LinearLayout.LayoutParams(-2,-2).apply { marginStart=dp(6) })
        pill.addView(pillDot, LinearLayout.LayoutParams(dp(7), dp(7)).apply { marginStart = dp(9) })

        var downRawX = 0f
        var downRawY = 0f
        var startX = 0
        var startY = 0
        var moved = false

        pill.setOnTouchListener { _, ev ->
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> {
                    downRawX = ev.rawX
                    downRawY = ev.rawY
                    startX = layoutParams.x
                    startY = layoutParams.y
                    moved = false
                    true
                }

                MotionEvent.ACTION_MOVE -> {
                    val dx = (ev.rawX - downRawX).toInt()
                    val dy = (ev.rawY - downRawY).toInt()
                    if (abs(dx) > 10 || abs(dy) > 10) moved = true
                    layoutParams.x = startX + dx
                    layoutParams.y = startY + dy
                    windowManager.updateViewLayout(rootContainer, layoutParams)
                    true
                }

                MotionEvent.ACTION_UP -> {
                    if (!moved) {
                        setExpanded(true)
                    } else {
                        val screenWidth = resources.displayMetrics.widthPixels
                        val snapLeft = layoutParams.x < screenWidth / 2
                        layoutParams.x = if (snapLeft) dp(10) else (screenWidth - pill.width - dp(10)).coerceAtLeast(dp(10))
                        savedPillX = layoutParams.x
                        savedPillY = layoutParams.y
                        windowManager.updateViewLayout(rootContainer, layoutParams)
                    }
                    true
                }

                else -> false
            }
        }
        return pill
    }

    private fun buildExpandedSheet(): LinearLayout {
        val sheet = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg("#FC181621", 28, "#665B536F", 1)
            setPadding(dp(12), dp(10), dp(12), dp(12))
            elevation = dp(12).toFloat()
        }

        // --- Header ---
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(2), dp(2), dp(2), dp(8))
        }

        headerDot = View(this).apply { background = roundedBg("#F59E0B", 5) }
        header.addView(headerDot, LinearLayout.LayoutParams(dp(10), dp(10)).apply { marginEnd = dp(8) })

        headerStatus = TextView(this).apply {
            text = "JARVIS · 连接中..."
            setTextColor(Color.parseColor("#E2E8F0"))
            textSize = 13f
            typeface = Typeface.DEFAULT_BOLD
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }
        header.addView(headerStatus, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        ttsToggleBtn = makeHeaderChip(if (ttsEnabled) "朗读开" else "朗读关", "#2C293F", "#CBD5E1") {
            ttsEnabled = !ttsEnabled
            OverlayPrefs.setTtsEnabled(this, ttsEnabled)
            updateTtsButton()
        }
        header.addView(ttsToggleBtn, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
            marginEnd = dp(6)
        })

        val abortBtn = makeHeaderChip("急停", "#451A1A", "#FCA5A5") {
            hubClient?.sendAbort()
        }
        header.addView(abortBtn, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
            marginEnd = dp(6)
        })

        val collapseBtn = makeHeaderChip("收起", "#2C293F", "#BAB3CC") {
            setExpanded(false)
        }
        header.addView(collapseBtn)
        sheet.addView(header)

        // --- Model Selector Bar & Inline Collapsible Picker ---
        val modelBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(2), 0, dp(2), dp(6))
        }
        modelChipBtn = TextView(this).apply {
            text = "模型：未加载 ▾"
            textSize = 12f
            setTextColor(Color.parseColor("#FFD1B6"))
            background = roundedBg("#392E3A", 12, "#C7A4FF", 1)
            setPadding(dp(14), dp(10), dp(14), dp(10))
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            setOnClickListener {
                isModelPickerOpen = !isModelPickerOpen
                updateModelSelectorUi()
            }
        }
        modelBar.addView(
            modelChipBtn,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT),
        )
        sheet.addView(modelBar)

        modelPickerContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(6), dp(6), dp(6), dp(6))
        }
        modelPickerScroll = ScrollView(this).apply {
            visibility = View.GONE
            background = roundedBg("#171522", 14, "#49405E", 1)
            addView(modelPickerContainer)
        }
        sheet.addView(
            modelPickerScroll,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(215)).apply {
                bottomMargin = dp(6)
            },
        )

        // --- Messages Scroll ---
        messagesContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(2), dp(4), dp(2), dp(4))
        }
        messagesScroll = ScrollView(this).apply {
            addView(messagesContainer)
        }
        sheet.addView(messagesScroll, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(190)))

        // --- Dynamic Approvals ---
        approvalsContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
        }
        sheet.addView(approvalsContainer, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))

        // --- Quick Chips ---
        val quickRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(6), 0, dp(6))
        }
        listOf("回到桌面", "返回", "向下滑", "打开 com.android.settings").forEach { cmd ->
            val label = if (cmd.startsWith("打开")) "系统设置" else cmd
            val chip = makeHeaderChip(label, "#2C293F", "#CBD5E1") {
                hubClient?.sendUserMessage(cmd, "text")
            }
            quickRow.addView(chip, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                marginEnd = dp(6)
            })
        }
        val quickScroll = HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            addView(quickRow)
        }
        sheet.addView(quickScroll)

        // --- Composer ---
        val composer = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = roundedBg("#2C293F", 24, "#44AFA6C5", 1)
            setPadding(dp(12), dp(4), dp(6), dp(4))
        }

        inputEdit = EditText(this).apply {
            hint = "想让我做什么？"
            setHintTextColor(Color.parseColor("#AFA6C5"))
            setTextColor(Color.parseColor("#F8FAFC"))
            background = null
            textSize = 14f
            maxLines = 2
            imeOptions = EditorInfo.IME_ACTION_SEND
            setOnEditorActionListener { _, actionId, _ ->
                if (actionId == EditorInfo.IME_ACTION_SEND) {
                    sendCurrentInput()
                    true
                } else {
                    false
                }
            }
        }
        composer.addView(inputEdit, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        micBtn = TextView(this).apply {
            text = "声"
            setTextColor(Color.WHITE)
            textSize = 16f
            gravity = Gravity.CENTER
            background = roundedBg("#49405E", 18)
            setOnClickListener { toggleVoiceInput() }
        }
        composer.addView(micBtn, LinearLayout.LayoutParams(dp(36), dp(36)).apply { marginEnd = dp(6) })

        val sendBtn = TextView(this).apply {
            text = "↑"
            textSize = 16f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            background = roundedBg("#775498", 18)
            setOnClickListener { sendCurrentInput() }
        }
        composer.addView(sendBtn, LinearLayout.LayoutParams(dp(36), dp(36)))

        sheet.addView(composer)
        return sheet
    }

    private fun makeHeaderChip(label: String, bgHex: String, textHex: String, onClick: () -> Unit): TextView {
        return TextView(this).apply {
            text = label
            textSize = 12f
            setTextColor(Color.parseColor(textHex))
            background = roundedBg(bgHex, 14, "#33BAB3CC", 1)
            setPadding(dp(10), dp(4), dp(10), dp(4))
            setOnClickListener { onClick() }
        }
    }

    private fun sendCurrentInput() {
        val text = inputEdit.text.toString().trim()
        if (text.isEmpty()) return
        hubClient?.sendUserMessage(text, "text")
        inputEdit.setText("")
        hideKeyboard()
    }

    private fun hideKeyboard() {
        val imm = getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
        imm.hideSoftInputFromWindow(inputEdit.windowToken, 0)
    }

    private fun setExpanded(expand: Boolean) {
        if (expand && approvals.waitingForCollapse) return
        isExpanded = expand
        if (expand) {
            savedPillX = layoutParams.x
            savedPillY = layoutParams.y
            collapsedPill.visibility = View.GONE
            expandedSheet.visibility = View.VISIBLE
            expandedSheet.translationY = dp(22).toFloat()
            expandedSheet.alpha = 0f
            expandedSheet.animate().alpha(1f).translationY(0f).setDuration(190).start()

            val screenW = resources.displayMetrics.widthPixels
            layoutParams.width = screenW - dp(20)
            layoutParams.height = WindowManager.LayoutParams.WRAP_CONTENT
            layoutParams.gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
            layoutParams.x = 0
            layoutParams.y = dp(18)
            // Clear FLAG_NOT_FOCUSABLE so EditText can receive keyboard input
            layoutParams.flags = WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH
            windowManager.updateViewLayout(rootContainer, layoutParams)
            messagesScroll.post { messagesScroll.fullScroll(View.FOCUS_DOWN) }
        } else {
            hideKeyboard()
            inputEdit.clearFocus()
            expandedSheet.visibility = View.GONE
            collapsedPill.visibility = View.VISIBLE

            layoutParams.width = WindowManager.LayoutParams.WRAP_CONTENT
            layoutParams.height = WindowManager.LayoutParams.WRAP_CONTENT
            layoutParams.gravity = Gravity.TOP or Gravity.START
            layoutParams.x = savedPillX
            layoutParams.y = savedPillY
            layoutParams.flags = WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
            windowManager.updateViewLayout(rootContainer, layoutParams)
        }
    }

    private fun updateTtsButton() {
        if (::ttsToggleBtn.isInitialized) {
            ttsToggleBtn.text = if (ttsEnabled) "朗读开" else "朗读关"
        }
    }

    private fun updateModelSelectorUi() {
        if (!::modelChipBtn.isInitialized) return
        val active = availableModels.firstOrNull { it.id == activeModelId }
        val arrow = if (isModelPickerOpen) "▴" else "▾"
        modelChipBtn.text = when {
            active != null -> "${active.label} $arrow"
            availableModels.isNotEmpty() -> "选择模型 $arrow"
            else -> "模型列表加载中 $arrow"
        }

        modelPickerScroll.visibility = if (isModelPickerOpen && availableModels.isNotEmpty()) {
            View.VISIBLE
        } else {
            View.GONE
        }

        if (!isModelPickerOpen) return
        modelPickerContainer.removeAllViews()

        // --- Inline OpenRouter Custom Model ID Input + Live Vision Catalog Search ---
        val orBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = roundedBg("#131C2E", 10, "#C7A4FF", 1)
            setPadding(dp(8), dp(4), dp(4), dp(4))
        }
        val orEdit = EditText(this).apply {
            hint = "OpenRouter 任意 ID 或搜词..."
            setHintTextColor(Color.parseColor("#AFA6C5"))
            setTextColor(Color.parseColor("#F8FAFC"))
            setText(orInputDraft)
            background = null
            textSize = 12f
            setSingleLine(true)
            imeOptions = EditorInfo.IME_ACTION_DONE
        }
        orBar.addView(orEdit, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        val useBtn = makeHeaderChip("使用", "#775498", "#FFFFFF") {
            val slug = orEdit.text.toString().trim()
            orInputDraft = slug
            if (slug.isEmpty()) {
                orSearchStatus = "请输入如 openai/gpt-4o-mini 或 qwen/qwen2.5-vl-72b-instruct:free"
                updateModelSelectorUi()
            } else {
                hideKeyboard()
                orSearchResults = emptyList()
                orSearchStatus = ""
                isModelPickerOpen = false
                updateModelSelectorUi()
                hubClient?.selectCustomOpenRouterModel(slug)
            }
        }
        orBar.addView(
            useBtn,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                marginStart = dp(4)
            },
        )

        val searchBtn = makeHeaderChip("搜库", "#2C293F", "#FFD1B6") {
            val q = orEdit.text.toString().trim()
            orInputDraft = q
            orSearchStatus = "正在搜索 OpenRouter 视觉模型..."
            orSearchResults = emptyList()
            updateModelSelectorUi()
            hubClient?.searchOpenRouterModels(q, visionOnly = true, limit = 20) { _, items, msg ->
                orSearchResults = items
                orSearchStatus = msg
                if (isModelPickerOpen) updateModelSelectorUi()
            }
        }
        orBar.addView(
            searchBtn,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                marginStart = dp(4)
            },
        )

        modelPickerContainer.addView(
            orBar,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                bottomMargin = dp(5)
            },
        )

        if (orSearchStatus.isNotBlank()) {
            val statusTv = TextView(this).apply {
                text = orSearchStatus
                textSize = 11f
                setTextColor(Color.parseColor("#FFD1B6"))
                setPadding(dp(4), 0, dp(4), dp(4))
            }
            modelPickerContainer.addView(statusTv)
        }

        for (hit in orSearchResults) {
            val hitRow = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                background = roundedBg("#392E3A", 10, "#775498", 1)
                setPadding(dp(10), dp(6), dp(10), dp(6))
                setOnClickListener {
                    hideKeyboard()
                    orInputDraft = hit.id
                    orSearchResults = emptyList()
                    orSearchStatus = ""
                    isModelPickerOpen = false
                    updateModelSelectorUi()
                    hubClient?.selectCustomOpenRouterModel(hit.id)
                }
            }
            val hitTitle = TextView(this).apply {
                text = "🌐 ${hit.id}"
                textSize = 12f
                typeface = Typeface.DEFAULT_BOLD
                setTextColor(Color.parseColor("#EFF6FF"))
            }
            val hitSub = TextView(this).apply {
                val ctxText = if (hit.contextLength > 0) " · ${hit.contextLength / 1000}k ctx" else ""
                text = "${hit.name}$ctxText"
                textSize = 10.5f
                setTextColor(Color.parseColor("#FFD1B6"))
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
            }
            hitRow.addView(hitTitle)
            hitRow.addView(hitSub)
            modelPickerContainer.addView(
                hitRow,
                LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                    bottomMargin = dp(4)
                },
            )
        }

        for (item in availableModels) {
            val isSelected = item.id == activeModelId
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                background = when {
                    isSelected -> roundedBg("#1E3A8A", 10, "#60A5FA", 1)
                    item.available -> roundedBg("#2C293F", 10, "#49405E", 1)
                    else -> roundedBg("#111827", 10, "#1F2937", 1)
                }
                setPadding(dp(10), dp(7), dp(10), dp(7))
                isClickable = true
                setOnClickListener {
                    if (!item.available) {
                        val reason = item.unavailableReason.ifBlank { "服务端未配置" }
                        addMessageView(
                            ChatMessage("", "system", "模型 [${item.label}] 不可用：$reason", "system", "alert", ""),
                            speak = false,
                        )
                    } else {
                        isModelPickerOpen = false
                        updateModelSelectorUi()
                        hubClient?.selectModel(item.id)
                    }
                }
            }

            val title = TextView(this).apply {
                val prefix = if (isSelected) "✓ " else ""
                text = "$prefix${item.label}"
                textSize = 12.5f
                typeface = if (isSelected) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
                setTextColor(
                    Color.parseColor(
                        when {
                            isSelected -> "#EFF6FF"
                            item.available -> "#E2E8F0"
                            else -> "#AFA6C5"
                        }
                    )
                )
            }
            val sub = TextView(this).apply {
                text = if (item.available) {
                    "${item.provider} · ${item.model}"
                } else {
                    "${item.provider} · 不可用（${item.unavailableReason.ifBlank { "未配置" }}）"
                }
                textSize = 10.5f
                setTextColor(Color.parseColor(if (item.available) "#BAB3CC" else "#F87171"))
            }

            row.addView(title)
            row.addView(sub)
            modelPickerContainer.addView(
                row,
                LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                    bottomMargin = dp(5)
                },
            )
        }
    }

    private fun updateConnectionUi(connected: Boolean, label: String) {
        headerStatus.text = "JARVIS · $label"
        updateStatusDotColor()
    }

    private fun updateStatusDotColor() {
        pillLabel.text = when {
            approvals.cards.isNotEmpty() -> "待确认!"
            runningGoal != null -> "执行中"
            else -> "JARVIS"
        }
        val colorHex = when {
            approvals.cards.isNotEmpty() -> "#F59E0B"
            !isConnected -> "#EF4444"
            runningGoal != null -> "#C7A4FF"
            else -> "#76E4BC"
        }
        pillDot.background = roundedBg(colorHex, 5)
        headerDot.background = roundedBg(colorHex, 5)
    }

    private fun addMessageView(msg: ChatMessage, speak: Boolean) {
        if (msg.id.isNotEmpty() && !renderedMsgIds.add(msg.id)) return

        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = when (msg.role) {
                "user" -> Gravity.END
                "assistant" -> Gravity.START
                else -> Gravity.CENTER_HORIZONTAL
            }
            setPadding(0, dp(3), 0, dp(3))
        }

        val bubble = TextView(this).apply {
            text = if (msg.source == "voice" && msg.role == "user") "🎤 ${msg.text}" else msg.text
            textSize = if (msg.role == "system") 11.5f else 13f
            setTextColor(
                Color.parseColor(
                    when {
                        msg.kind == "alert" -> "#FECACA"
                        msg.role == "user" -> "#FFFFFF"
                        msg.role == "assistant" -> "#E2E8F0"
                        else -> "#BAB3CC"
                    }
                )
            )
            background = when {
                msg.kind == "alert" -> roundedBg("#451A1A", 12, "#7F1D1D", 1)
                msg.role == "user" -> roundedBg("#775498", 14)
                msg.role == "assistant" -> roundedBg("#2C293F", 14, "#49405E", 1)
                else -> roundedBg("#201D2E", 12)
            }
            setPadding(dp(10), dp(6), dp(10), dp(6))
            maxWidth = (resources.displayMetrics.widthPixels * 0.78f).toInt()
        }

        row.addView(bubble)
        messagesContainer.addView(row)
        messagesScroll.post { messagesScroll.fullScroll(View.FOCUS_DOWN) }

        if (speak && msg.role == "assistant" && msg.kind == "reply") {
            speakIfEnabled(msg.text)
        }
    }

    private fun answerApproval(item: ApprovalItem, approved: Boolean) {
        val client = hubClient ?: return
        if (!isConnected || !approvals.choose(item, approved)) return
        if (approved) {
            // Return input focus to the target app before the Hub wakes the executor.
            setExpanded(false)
            rootContainer.postDelayed({
                if (hubClient === client && isConnected && approvals.finishCollapse(item)) {
                    client.sendApproval(item.approvalId, true)
                }
            }, 150L)
        } else {
            client.sendApproval(item.approvalId, false)
        }
        renderApprovals()
        updateStatusDotColor()
    }

    private fun renderApprovals() {
        approvalsContainer.removeAllViews()
        for (item in approvals.cards) {
            if (item.status != "pending") continue
            val card = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                background = roundedBg("#3B2808", 14, "#F59E0B", 1)
                setPadding(dp(10), dp(8), dp(10), dp(8))
            }
            val title = TextView(this).apply {
                text = "⚠️ 高危操作待确认：${item.action}"
                setTextColor(Color.parseColor("#FDE68A"))
                textSize = 13f
                typeface = Typeface.DEFAULT_BOLD
            }
            val body = TextView(this).apply {
                text = "${item.reason}\n参数：${item.argsJson}"
                setTextColor(Color.parseColor("#FEF3C7"))
                textSize = 11.5f
                setPadding(0, dp(4), 0, dp(8))
            }
            val btnRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
            val approveBtn = Button(this).apply {
                text = "允许本次执行"
                setTextColor(Color.parseColor("#052E16"))
                background = roundedBg("#76E4BC", 10)
                setOnClickListener { answerApproval(item, true) }
            }
            val rejectBtn = Button(this).apply {
                text = "拒绝"
                setTextColor(Color.parseColor("#FECACA"))
                background = roundedBg("#7F1D1D", 10)
                setOnClickListener { answerApproval(item, false) }
            }
            btnRow.addView(approveBtn, LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(8) })
            btnRow.addView(rejectBtn, LinearLayout.LayoutParams(0, dp(38), 1f))

            card.addView(title)
            card.addView(body)
            card.addView(btnRow)
            approvalsContainer.addView(
                card,
                LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                    topMargin = dp(6)
                }
            )
        }
    }

    private fun toggleVoiceInput() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            addMessageView(
                ChatMessage("", "system", "请先在 JARVIS 主界面授予麦克风权限，或直接使用输入法语音键。", "system", "alert", ""),
                speak = false
            )
            return
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            toggleFallbackAudioRecording()
            return
        }

        if (isRecording) {
            speechRecognizer?.stopListening()
            setRecordingUi(false)
            return
        }

        if (speechRecognizer == null) {
            speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
                setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) = setRecordingUi(true)
                    override fun onBeginningOfSpeech() = Unit
                    override fun onRmsChanged(rmsdB: Float) = Unit
                    override fun onBufferReceived(buffer: ByteArray?) = Unit
                    override fun onEndOfSpeech() = setRecordingUi(false)
                    override fun onError(error: Int) {
                        setRecordingUi(false)
                        headerStatus.text = "JARVIS · 语音识别未命中($error)"
                    }

                    override fun onResults(results: Bundle?) {
                        setRecordingUi(false)
                        val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim()
                        if (!text.isNullOrEmpty()) {
                            inputEdit.setText("")
                            hubClient?.sendUserMessage(text, "voice")
                        }
                    }

                    override fun onPartialResults(partialResults: Bundle?) {
                        val partial = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                        if (!partial.isNullOrEmpty()) inputEdit.setText(partial)
                    }

                    override fun onEvent(eventType: Int, params: Bundle?) = Unit
                })
            }
        }

        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
        }
        speechRecognizer?.startListening(intent)
        setRecordingUi(true)
    }

    private fun setRecordingUi(active: Boolean) {
        isRecording = active
        micBtn.background = roundedBg(if (active) "#EF4444" else "#49405E", 18)
        if (active) {
            headerStatus.text = "JARVIS · 正在聆听..."
        }
    }

    private fun releaseMediaRecorder(deleteFile: Boolean) {
        runCatching { mediaRecorder?.stop() }
        runCatching { mediaRecorder?.reset() }
        runCatching { mediaRecorder?.release() }
        mediaRecorder = null
        if (deleteFile) {
            voiceRecordingFile?.delete()
            voiceRecordingFile = null
        }
    }

    private fun toggleFallbackAudioRecording() {
        if (isRecording && mediaRecorder != null) {
            val recorded = voiceRecordingFile
            releaseMediaRecorder(deleteFile = false)
            voiceRecordingFile = null
            setRecordingUi(false)
            if (recorded == null || !recorded.exists() || recorded.length() < 512L) {
                recorded?.delete()
                headerStatus.text = "JARVIS · 录音过短，已取消"
                return
            }
            headerStatus.text = "JARVIS · 正在上传语音转写..."
            hubClient?.uploadVoiceAudio(recorded) { ok, msg ->
                headerStatus.text = if (ok) "JARVIS · $msg" else "JARVIS · 已连接"
                if (!ok) {
                    addMessageView(
                        ChatMessage("", "system", msg, "system", "alert", ""),
                        speak = false,
                    )
                }
            }
            return
        }

        val outFile = File(cacheDir, "jarvis_voice_${System.currentTimeMillis()}.m4a")
        try {
            val recorder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                MediaRecorder(this)
            } else {
                @Suppress("DEPRECATION")
                MediaRecorder()
            }
            recorder.apply {
                setAudioSource(MediaRecorder.AudioSource.MIC)
                setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
                setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
                setAudioSamplingRate(16000)
                setAudioEncodingBitRate(32000)
                setOutputFile(outFile.absolutePath)
                prepare()
                start()
            }
            mediaRecorder = recorder
            voiceRecordingFile = outFile
            setRecordingUi(true)
            headerStatus.text = "JARVIS · 录音中（再点🎤发送转写）"
        } catch (e: Exception) {
            outFile.delete()
            releaseMediaRecorder(deleteFile = true)
            setRecordingUi(false)
            addMessageView(
                ChatMessage("", "system", "录音启动失败：${e.message ?: "请检查麦克风占用"}", "system", "alert", ""),
                speak = false,
            )
        }
    }

    private fun createNotificationChannel() {
        val mgr = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channel = NotificationChannel(
            CHANNEL_ID,
            "JARVIS 悬浮交互框",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "保持 JARVIS 悬浮交互胶囊在线"
        }
        mgr.createNotificationChannel(channel)
    }

    private fun buildNotification(): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, OverlayService::class.java).apply { action = ACTION_STOP },
            PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("JARVIS 悬浮交互框运行中")
            .setContentText("点击打开设置，或点右侧停止悬浮框")
            .setOngoing(true)
            .setContentIntent(openIntent)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "停止", stopIntent)
            .build()
    }
}
