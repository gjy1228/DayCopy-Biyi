package com.daycopy.app

import android.app.Activity
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.widget.*

class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = getSharedPreferences("clipai", MODE_PRIVATE)
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
        }
        val urlInput = EditText(this).apply {
            hint = "Ollama 地址"
            setText(prefs.getString("ollama", "http://127.0.0.1:11434"))
        }
        val modelInput = EditText(this).apply {
            hint = "模型"
            setText(prefs.getString("model", "qwen2.5-coder:7b"))
        }
        val status = TextView(this)
        val toggle = Button(this).apply { text = "启动监听" }
        toggle.setOnClickListener {
            prefs.edit()
                .putString("ollama", urlInput.text.toString().trim())
                .putString("model", modelInput.text.toString().trim())
                .apply()
            val intent = Intent(this@MainActivity, ClipService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O)
                startForegroundService(intent) else startService(intent)
            status.text = "监听已启动。复制英文试试，粘贴应是中文。\n" +
                "若不触发：设置→应用→ClipAI→权限给「读取剪贴板」，省电策略设无限制。"
        }
        val stop = Button(this).apply { text = "停止监听" }
        stop.setOnClickListener {
            stopService(Intent(this@MainActivity, ClipService::class.java))
            status.text = "已停止"
        }
        layout.addView(urlInput); layout.addView(modelInput)
        layout.addView(toggle); layout.addView(stop); layout.addView(status)
        setContentView(layout)
    }
}
