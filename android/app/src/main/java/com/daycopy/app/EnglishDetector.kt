package com.daycopy.app

/** 英文散文判定，移植自 clipai.py is_auto_english（保守：宁漏勿误）。 */
object EnglishDetector {
    private val codeLineStart = Regex(
        """^\s*(def|class|import|from|function|return|var|let|const|public|private|protected|static|void|int|float|double|bool|if|else|elif|for|while|switch|case|try|catch|throw|new|package|namespace|using|#include|#define|SELECT|INSERT|UPDATE|DELETE|CREATE|DROP)\b""")
    private val shellStart = Regex(
        """^\s*(sudo|cd|ls|cp|mv|rm|mkdir|cat|echo|grep|sed|awk|curl|wget|git|ssh|scp|python3?|pip3?|npm|yarn|brew|docker|kubectl|chmod|chown|launchctl|defaults|osascript|pbcopy|pbpaste|ollama)\b""")
    private val codeOperators = listOf("=>","==","!=" ,">=","<=","&&","||","::","->","+=","-=","++","--","/*","*/","</","/>")
    private val wordRe = Regex("""[A-Za-z]+(?:['‘’-][A-Za-z]+)*""")

    fun isAutoEnglish(text: String?): Boolean {
        if (text.isNullOrEmpty()) return false
        val s = text.trim()
        if (s.length < 8 || s.length > 20000) return false
        if ("://" in s || Regex("""\bwww\.\S+""").containsMatchIn(s)) return false
        if (Regex("""\S+@\S+\.\S+""").containsMatchIn(s)) return false
        if (Regex("""^(/|~/|\./|\.\./|[A-Za-z]:\\)""").containsMatchIn(s)) return false
        if ('\\' in s) return false
        if (codeOperators.any { it in s }) return false
        val codeSyms = "{}[]<>=+*|~^`$#@_".sumOf { c -> s.count { it == c } }
        if (codeSyms >= 3 || codeSyms.toDouble() / s.length > 0.02) return false
        if (s.count { it == ';' } >= 2 || s.count { it == '(' } >= 3) return false
        if (Regex("""\s--?[A-Za-z][\w-]*(\s|=|$)""").containsMatchIn(s)) return false
        for (line in s.lines()) {
            if (codeLineStart.containsMatchIn(line) || shellStart.containsMatchIn(line)) return false
            if (Regex("""^\s*(//|/\*|\*|#|>|$)\s""").containsMatchIn(line)) return false
        }
        val tokens = s.split(Regex("""\s+""")).filter { it.isNotEmpty() }
        if (tokens.size < 2) return false
        var wordLike = 0; var identLike = 0
        for (tok in tokens) {
            val core = tok.trim('.', ',', ';', ':', '!', '?', '"', '\'', '(', ')', '“', '”', '‘', '’', '？', '！', '，', '。', '；', '：')
            if (wordRe.matches(core)) wordLike++
            if ('_' in tok || Regex("""[a-z][A-Z]""").containsMatchIn(tok) ||
                Regex("""[A-Za-z]+[0-9]+[A-Za-z0-9]*""").matches(core)) identLike++
        }
        if (wordLike.toDouble() / tokens.size < 0.8) return false
        if (identLike >= 1) return false
        val letters = s.count { it in 'A'..'Z' || it in 'a'..'z' }
        val cjk = s.count { it in '一'..'鿿' }
        val digits = s.count { it.isDigit() }
        val nonspace = s.count { !it.isWhitespace() }
        if (letters < 6 || letters.toDouble() / nonspace < 0.65) return false
        if (cjk > 2 || (cjk > 0 && letters.toDouble() / (letters + cjk) < 0.95)) return false
        if (digits.toDouble() / nonspace > 0.2) return false
        val vowels = s.count { it in "aeiouAEIOU" }
        if (vowels.toDouble() / letters < 0.2) return false
        return true
    }

    fun isAutoSummary(text: String?): Boolean {
        if (text.isNullOrEmpty()) return false
        val s = text.trim()
        return s.length in 800..20000 && codeOperators.sumOf { op ->
            s.split(op).size - 1
        } < 3
    }
}
