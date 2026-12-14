package com.daycopy.app

import android.app.*
import android.content.*
import android.os.*
import androidx.core.app.NotificationCompat
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/**
 * 前台服务监听剪贴板。
 * 安卓 10+ 后台应用读剪贴板被系统拦截，前台服务+常驻通知是常规绕法；
 * 部分 ROM（小米澎湃等）仍可能限制，需在设置里给「读取剪贴板」权限并关省电限制。
 */
class ClipService : Service() {
    private lateinit var clipboard: ClipboardManager
    private val executor = Executors.newSingleThreadExecutor()
    @Volatile private var lastWritten: String? = null
    @Volatile private var processing = false

    private val listener = ClipboardManager.OnPrimaryClipChangedListener {
        val text = clipboard.primaryClip
            ?.takeIf { it.itemCount > 0 }
            ?.getItemAt(0)?.coerceToText(this)?.toString()
            ?: return@OnPrimaryClipChangedListener
        if (text == lastWritten || processing) return@OnPrimaryClipChangedListener
        val prompt = when {
            EnglishDetector.isAutoSummary(text) ->
                "总结下面内容的要点，用简洁的中文条目列出。只输出总结。\n\n$text"
            EnglishDetector.isAutoEnglish(text) ->
                "把下面这段英文翻译成自然流畅的中文。只输出中文译文，不要解释，不要保留英文原文。\n\n$text"
            else -> return@OnPrimaryClipChangedListener
        }
        processing = true
        executor.execute {
            try {
                val result = callOllama(prompt)
                if (!result.isNullOrBlank()) {
                    // 处理期间用户复制了新内容则不覆盖
                    val now = clipboard.primaryClip?.getItemAt(0)
                        ?.coerceToText(this)?.toString()
                    if (now == text) {
                        lastWritten = result.trim()
                        clipboard.setPrimaryClip(
                            ClipData.newPlainText("clipai", lastWritten))
                    }
                }
            } catch (e: Exception) {
                // 连不上 MacBook（不在同一 Tailscale/局域网）时静默，不打扰
            } finally {
                processing = false
            }
        }
    }

    private fun callOllama(prompt: String): String? {
        val prefs = getSharedPreferences("clipai", MODE_PRIVATE)
        val base = prefs.getString("ollama", "http://127.0.0.1:11434")
        val model = prefs.getString("model", "qwen2.5-coder:7b")
        val conn = URL("$base/api/generate").openConnection() as HttpURLConnection
        conn.requestMethod = "POST"
        conn.connectTimeout = 5000
        conn.readTimeout = 120000
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        val body = JSONObject()
            .put("model", model).put("prompt", prompt).put("stream", false)
        conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        if (conn.responseCode != 200) return null
        val resp = conn.inputStream.bufferedReader().readText()
        return JSONObject(resp).optString("response")
    }

    override fun onCreate() {
        super.onCreate()
        clipboard = getSystemService(ClipboardManager::class.java)
        val channel = NotificationChannel(
            "clipai", "ClipAI 监听", NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java)
            .createNotificationChannel(channel)
        val notification = NotificationCompat.Builder(this, "clipai")
            .setContentTitle("ClipAI 运行中")
            .setContentText("复制英文自动翻译，复制长文自动总结")
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setOngoing(true)
            .build()
        startForeground(1, notification)
        clipboard.addPrimaryClipChangedListener(listener)
    }

    override fun onDestroy() {
        clipboard.removePrimaryClipChangedListener(listener)
        executor.shutdown()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
