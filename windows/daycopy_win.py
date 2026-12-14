#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ClipAI Windows 版 — 复制即处理。

复制英文散文自动翻译成中文；复制长文自动总结；前缀 译:/总结:/润色:/解释:/答:
后端默认本机 Ollama（localhost:11434，qwen3:8b，RTX 5060 8GB CUDA 全显存）；
远程 MacBook Ollama 作备用：clipai-win ollama http://127.0.0.1:11434
clipai-win model qwen2.5-coder:7b。
剪贴板走 ctypes Win32 API（CF_UNICODETEXT + 序列号），零第三方依赖；
托盘模式可选装 pystray+Pillow，没装自动退回控制台后台。
"""
import getpass, hashlib, json, os, re, sys, time, threading
import urllib.error, urllib.parse, urllib.request

urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))

for _s in (sys.stdout, sys.stderr):  # CLI/JSON 一律 UTF-8，不吃控制台 GBK
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

APPDATA = os.environ.get("APPDATA") or os.path.expanduser("~")
CONFIG_DIR = os.path.join(APPDATA, "ClipAI")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
LOG_PATH = os.path.join(CONFIG_DIR, "clipai.log")
BACKUP_PATH = os.path.join(CONFIG_DIR, "clipai-originals.log")
PID_PATH = os.path.join(CONFIG_DIR, "daemon.pid")
PID_JSON_PATH = os.path.join(CONFIG_DIR, "daemon.json")
DEFAULTS = {"model": "qwen3:8b",
            "ollama": "http://127.0.0.1:11434",
            "poll": 0.5, "auto_translate": True, "auto_summary": True,
            "provider": "ollama", "api_keys": {}, "api_models": {},
            "api_bases": {}, "fallback_ollama": True, "api_timeout": 120,
            "style": "default", "target_lang": "中文"}

# ---- 三方 AI 接入（OpenAI 兼容协议，一套代码通吃各家）----
# 默认仍是本地 Ollama（不上传）。切到三方后，触发处理的文字会上传到
# 该服务商服务器并按量计费——切换命令会明示，status 里 upload=true。
# 预设地址/示例模型 2026-12-13 核对各家官方文档；模型可随时用
# clipai model <名称> 改，地址可用 clipai api-base <url> 改。
VERSION = "1.1.4"  # 历史/风格/目标语言/云端引导
PROVIDERS = {
    "ollama":      {"label": "本地 Ollama（不上传）", "base": "", "model": "", "env": ()},
    "deepseek":    {"label": "DeepSeek", "base": "https://api.deepseek.com",
                    "model": "deepseek-v4-flash", "env": ("DEEPSEEK_API_KEY",)},
    "qwen":        {"label": "通义千问（阿里云百炼）",
                    "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    "model": "qwen-plus", "env": ("DASHSCOPE_API_KEY",)},
    "kimi":        {"label": "Kimi（月之暗面）", "base": "https://api.moonshot.cn/v1",
                    "model": "kimi-k3", "env": ("MOONSHOT_API_KEY",)},
    "zhipu":       {"label": "智谱 GLM", "base": "https://open.bigmodel.cn/api/paas/v4",
                    "model": "glm-5.3-flash", "env": ("ZHIPU_API_KEY", "GLM_API_KEY")},
    "siliconflow": {"label": "硅基流动", "base": "https://api.siliconflow.cn/v1",
                    "model": "deepseek-ai/DeepSeek-V4-Flash",
                    "env": ("SILICONFLOW_API_KEY",)},
    "openai":      {"label": "OpenAI", "base": "https://api.openai.com/v1",
                    "model": "", "env": ("OPENAI_API_KEY",)},
    "openrouter":  {"label": "OpenRouter", "base": "https://openrouter.ai/api/v1",
                    "model": "", "env": ("OPENROUTER_API_KEY",)},
    "custom":      {"label": "自定义（OpenAI 兼容）", "base": "", "model": "", "env": ()},
}

def provider_name(cfg):
    name = str(cfg.get("provider") or "ollama").lower()
    return name if name in PROVIDERS else "ollama"

def _cfg_dict(cfg, field):
    v = cfg.get(field)
    return v if isinstance(v, dict) else {}

def api_base(cfg):
    name = provider_name(cfg)
    base = _cfg_dict(cfg, "api_bases").get(name)
    return base if isinstance(base, str) and base else PROVIDERS[name]["base"]

def api_model(cfg):
    name = provider_name(cfg)
    if name == "ollama":
        return cfg.get("model", "")
    model = _cfg_dict(cfg, "api_models").get(name)
    return model if isinstance(model, str) and model else PROVIDERS[name]["model"]

def api_key(cfg):
    # 返回 (密钥, 来源)；环境变量优先于配置文件。密钥永不进日志/status。
    name = provider_name(cfg)
    if name == "ollama":
        return "", "none"
    for var in ("CLIPAI_API_KEY",) + PROVIDERS[name]["env"]:
        if os.environ.get(var):
            return os.environ[var], "env:" + var
    key = _cfg_dict(cfg, "api_keys").get(name)
    key = key if isinstance(key, str) else ""
    return key, ("config" if key else "none")

def normalize_ollama_url(url):
    """localhost 改写 127.0.0.1：Windows 上 getaddrinfo 把 ::1 排前面，
    Ollama 只听 IPv4，每次连接先在 ::1 上等约 2 秒才回落（B-04 实测）。
    只改主机名，端口/路径原样；不回写用户配置文件。"""
    try:
        p = urllib.parse.urlparse(str(url or ""))
        if (p.hostname or "").lower() != "localhost":
            return str(url or "").rstrip("/")
        netloc = "127.0.0.1" + (f":{p.port}" if p.port else "")
        return urllib.parse.urlunparse(p._replace(netloc=netloc)).rstrip("/")
    except Exception:
        return str(url or "").rstrip("/")

def ollama_base(cfg):
    return normalize_ollama_url(cfg.get("ollama", ""))

def provider_info(cfg):
    name = provider_name(cfg)
    key, source = api_key(cfg)
    return {"version": VERSION, "provider": name,
            "provider_label": PROVIDERS[name]["label"],
            "effective_model": api_model(cfg),
            "api_base": api_base(cfg) if name != "ollama" else ollama_base(cfg),
            "key_set": bool(key), "key_source": source,
            "fallback_ollama": bool(cfg.get("fallback_ollama", True)),
            "mode": "local" if name == "ollama" else "cloud",
            "upload": name != "ollama"}

def _api_urlopen(req, timeout):
    # 本地/局域网/Tailscale 地址直连不走代理；公网三方走系统代理环境变量
    host = urllib.parse.urlparse(req.full_url).hostname or ""
    if host in ("localhost",) or host.startswith(("127.", "192.168.", "10.", "100.")):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req, timeout=timeout)
    return urllib.request.build_opener().open(req, timeout=timeout)

def openai_generate(cfg, prompt):
    name = provider_name(cfg)
    base, model = api_base(cfg), api_model(cfg)
    key, _ = api_key(cfg)
    if not base:
        raise RuntimeError(f"{name} 未设接口地址，先运行 clipai api-base <url>")
    if not model:
        raise RuntimeError(f"{name} 未设模型，先运行 clipai model <模型名>")
    if not key:
        raise RuntimeError(f"{name} 未设 API 密钥，先运行 clipai api-key（隐藏输入）")
    payload = json.dumps({
        "model": model, "stream": False,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")  # 不传 temperature：Kimi 等家参数固定，传了会报错
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions", data=payload,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key,
                 "User-Agent": "ClipAI/" + VERSION})
    try:
        with _api_urlopen(req, timeout=cfg.get("api_timeout", 120)) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"{PROVIDERS[name]['label']} 接口报错 HTTP {e.code}：{detail}")
    try:
        content = data["choices"][0]["message"]["content"]
    except Exception:
        raise RuntimeError(f"{PROVIDERS[name]['label']} 返回格式异常：{str(data)[:200]}")
    if isinstance(content, list):  # 部分服务商返回分段数组
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return (content or "").strip()

def generate(cfg, prompt):
    # 统一入口：本地或三方；三方失败且开了兜底则回落本地 Ollama，不丢活
    if provider_name(cfg) == "ollama":
        return ollama_generate(cfg, prompt)
    try:
        return openai_generate(cfg, prompt)
    except Exception as e:
        if not cfg.get("fallback_ollama", True):
            raise
        try:
            log(f"provider {provider_name(cfg)} failed, fallback ollama: {e}")
        except Exception:
            pass
        try:
            return ollama_generate(cfg, prompt)
        except Exception as e2:
            raise RuntimeError(f"三方失败（{e}）；本地兜底也失败（{e2}）")

def provider_cli(cfg, args, json_mode):
    # 处理 provider/api-key/api-model/api-base/fallback 命令；非本组返回 None
    cmd = args[0]
    if cmd not in ("provider", "api-key", "api-model", "api-base", "fallback"):
        return None
    name = provider_name(cfg)
    if cmd == "provider":
        if len(args) == 1 or args[1] == "list":
            rows = [{"name": k, "label": v["label"], "base": v["base"],
                     "default_model": v["model"], "current": k == name}
                    for k, v in PROVIDERS.items()]
            if json_mode:
                print(json.dumps({"current": provider_info(cfg), "providers": rows},
                                 ensure_ascii=False, indent=2))
            else:
                print(f"当前：{name}（{PROVIDERS[name]['label']}）模型={api_model(cfg)}")
                for r in rows:
                    mark = "*" if r["current"] else " "
                    print(f" {mark} {r['name']:<12} {r['label']}  {r['default_model']}")
                print("切换：clipai provider <名字>；切回本地：clipai provider ollama")
            return 0
        if args[1] == "test":
            t0 = time.time()
            try:
                out = generate(cfg, "只回复两个字：通了")
                ok, err = bool(out), ""
            except Exception as e:
                out, ok, err = "", False, str(e)
            info = provider_info(cfg)
            result = {"ok": ok, "provider": name, "model": info["effective_model"],
                      "seconds": round(time.time() - t0, 2),
                      "reply": out[:50], "error": err}
            print(json.dumps(result, ensure_ascii=False, indent=2) if json_mode else
                  (f"{name}/{info['effective_model']} 通，{result['seconds']}s，回复：{out[:50]}"
                   if ok else f"{name} 不通：{err}"))
            return 0 if ok else 1
        target = args[1].lower()
        if target not in PROVIDERS:
            print(f"没有这个服务商：{target}。可选：{', '.join(PROVIDERS)}")
            return 2
        cfg["provider"] = target
        save_config(cfg)
        info = provider_info(cfg)
        if json_mode:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"已切到 {target}（{PROVIDERS[target]['label']}）模型={info['effective_model'] or '未设'}")
            if target != "ollama":
                print("注意：之后复制触发的文字会上传到该服务商处理并按量计费，不再是本地不上传。")
                if not info["key_set"]:
                    print("下一步：clipai api-key 填密钥（隐藏输入，不进聊天/命令历史）；"
                          "填好前失败会自动回落本地 Ollama。")
                if not info["effective_model"]:
                    print("下一步：clipai model <模型名> 设模型。")
                if not info["api_base"]:
                    print("下一步：clipai api-base <接口地址> 设地址。")
        return 0
    if cmd == "api-key":
        if name == "ollama":
            print("当前是本地 Ollama，不需要密钥。先 clipai provider <名字> 切三方。")
            return 2
        if len(args) > 1 and args[1] == "clear":
            (cfg.setdefault("api_keys", {})).pop(name, None)
            save_config(cfg)
            print(f"已清除 {name} 保存在配置里的密钥（环境变量不受影响）")
            return 0
        if len(args) > 1:
            print("不要把密钥写在命令里（会进历史记录）。直接运行 clipai api-key 隐藏输入。")
            return 2
        key = getpass.getpass(f"粘贴 {PROVIDERS[name]['label']} 的 API 密钥（输入不显示）: ").strip()
        if not key:
            print("没输入，取消。")
            return 2
        cfg.setdefault("api_keys", {})[name] = key
        save_config(cfg)
        print(f"{name} 密钥已保存（配置权限 600）。测一下：clipai provider test")
        return 0
    if cmd in ("api-model", "api-base"):
        field = "api_models" if cmd == "api-model" else "api_bases"
        if name == "ollama":
            print("当前是本地 Ollama：模型用 clipai model，地址用 clipai ollama。")
            return 2
        if len(args) > 1:
            cfg.setdefault(field, {})[name] = args[1].rstrip("/") if cmd == "api-base" else args[1]
            save_config(cfg)
        print(_cfg_dict(cfg, field).get(name) or
              (api_model(cfg) if cmd == "api-model" else api_base(cfg)))
        return 0
    if cmd == "fallback":
        if len(args) > 1:
            val = args[1].lower()
            if val not in ("on", "off", "true", "false", "1", "0"):
                print("用法: clipai fallback [on|off]")
                return 2
            cfg["fallback_ollama"] = val in ("on", "true", "1")
            save_config(cfg)
        state = bool(cfg.get("fallback_ollama", True))
        print(json.dumps({"fallback_ollama": state}, ensure_ascii=False) if json_mode
              else f"三方失败回落本地 Ollama={'开' if state else '关'}")
        return 0
    return None


# ---- 历史 / 风格 / 目标语言（v1.1.4）----
HISTORY_PATH = os.path.join(CONFIG_DIR, "history.json")
HISTORY_MAX = 50
STYLES = {
    "default": "",
    "formal": "译文用正式书面语，措辞严谨得体。",
    "casual": "译文用口语化表达，像日常聊天一样自然。",
    "academic": "译文用学术写作风格，术语准确、句式严谨。",
    "technical": "译文用技术文档风格，术语保留行业通用译法，简洁精确。",
    "simple": "译文用最简单的说法，小学生也能看懂，避免生词和长句。",
}

def style_name(cfg):
    s = str(cfg.get("style") or "default").lower()
    return s if s in STYLES else "default"

def target_lang(cfg):
    t = cfg.get("target_lang")
    return t.strip() if isinstance(t, str) and t.strip() else "中文"

def load_history():
    """历史损坏/缺失/类型不对一律回空表，不崩。"""
    try:
        with open(HISTORY_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [e for e in data if isinstance(e, dict)][-HISTORY_MAX:]
    except Exception:
        pass
    return []

def record_history(action, body, result):
    """处理成功记一条（原文/结果各截断 200 字），最多留 50 条。"""
    try:
        hist = load_history()
        hist.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                     "action": action,
                     "input": str(body)[:200],
                     "output": str(result)[:200]})
        hist = hist[-HISTORY_MAX:]
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(hist, f, ensure_ascii=False, indent=2)
        try:
            os.chmod(HISTORY_PATH, 0o600)
        except Exception:
            pass
    except Exception:
        pass

def history_cli(cfg, args, json_mode):
    """daycopy history [--json] [n|clear]；非本组返回 None。"""
    if not args or args[0] != "history":
        return None
    if len(args) > 1 and args[1] == "clear":
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(HISTORY_PATH, "w", encoding="utf-8") as f:
                json.dump([], f)
        except Exception:
            pass
        print(json.dumps({"history": [], "cleared": True}, ensure_ascii=False)
              if json_mode else "历史已清空")
        return 0
    n = 20
    if len(args) > 1:
        try:
            n = int(args[1])
            if n <= 0:
                raise ValueError
        except Exception:
            print("用法: daycopy history [--json] [条数|clear]")
            return 2
    hist = load_history()[-n:]
    if json_mode:
        print(json.dumps({"history": hist, "count": len(hist)},
                         ensure_ascii=False, indent=2))
    elif not hist:
        print("暂无历史。复制英文翻译一次，这里就会有记录。")
    else:
        for e in hist:
            print(f"{e.get('time','')} [{e.get('action','')}] "
                  f"{e.get('input','')[:60]} -> {e.get('output','')[:60]}")
    return 0

def style_lang_cli(cfg, args, json_mode):
    """daycopy style [名称] / daycopy lang [名称]；坏值退出码 2 不改配置。"""
    if not args or args[0] not in ("style", "lang"):
        return None
    if args[0] == "style":
        if len(args) > 1:
            val = args[1].lower()
            if val not in STYLES:
                print(f"没有这个风格：{args[1]}。可选：{', '.join(STYLES)}")
                return 2
            cfg["style"] = val
            save_config(cfg)
        cur = style_name(cfg)
        print(json.dumps({"style": cur, "styles": list(STYLES)},
                         ensure_ascii=False) if json_mode else
              f"翻译风格={cur}（可选：{', '.join(STYLES)}，免重启）")
        return 0
    if len(args) > 1:
        val = args[1].strip()
        if not val or len(val) > 30 or any(c in val for c in "\n\r"):
            print("用法: daycopy lang [目标语言]，如 daycopy lang 日文")
            return 2
        cfg["target_lang"] = val
        save_config(cfg)
    cur = target_lang(cfg)
    print(json.dumps({"target_lang": cur}, ensure_ascii=False) if json_mode
          else f"目标语言={cur}（自动翻译按此出，免重启）")
    return 0

def cloud_cli(cfg, args, json_mode):
    """daycopy cloud：一条命令走完选云端服务商全流程。
    列预设 -> 选服务商 -> 隐藏输密钥 -> 真发一条验证 -> 成功才切换落盘；
    任一步失败/取消都不改配置。非本组返回 None。"""
    if not args or args[0] != "cloud":
        return None
    import copy
    names = [k for k in PROVIDERS if k != "ollama"]
    print("云端模型：不用装本地模型，复制触发的文字会上传服务商处理并按量计费。")
    print("可选服务商：")
    for i, k in enumerate(names, 1):
        print(f"  {i}. {k:<12} {PROVIDERS[k]['label']}  默认模型 {PROVIDERS[k]['model'] or '需自填'}")
    try:
        pick = input("输入编号或名字（回车取消）: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("已取消，配置未改。")
        return 2
    if not pick:
        print("已取消，配置未改。")
        return 2
    if pick.isdigit() and 1 <= int(pick) <= len(names):
        target = names[int(pick) - 1]
    elif pick in names:
        target = pick
    else:
        print(f"没有这个服务商：{pick}。配置未改。")
        return 2
    trial = copy.deepcopy(cfg)
    trial["provider"] = target
    if target == "custom" or not PROVIDERS[target]["base"]:
        try:
            base = input("接口地址（OpenAI 兼容，如 https://api.example.com/v1）: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("已取消，配置未改。")
            return 2
        if not base:
            print("没填地址，取消。配置未改。")
            return 2
        trial.setdefault("api_bases", {})[target] = base.rstrip("/")
    if not api_model(trial):
        try:
            model = input("模型名: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("已取消，配置未改。")
            return 2
        if not model:
            print("没填模型，取消。配置未改。")
            return 2
        trial.setdefault("api_models", {})[target] = model
    key = getpass.getpass(f"粘贴 {PROVIDERS[target]['label']} 的 API 密钥（输入不显示）: ").strip()
    if not key:
        print("没输入密钥，取消。配置未改。")
        return 2
    trial.setdefault("api_keys", {})[target] = key
    print(f"验证中：真发一条小请求到 {target}/{api_model(trial)} ...")
    t0 = time.time()
    try:
        out = openai_generate(trial, "只回复两个字：通了")
        if not out:
            raise RuntimeError("返回为空")
    except Exception as e:
        print(f"验证失败：{e}")
        print("配置未改，仍走原来的。检查密钥/模型/地址后重跑 daycopy cloud。")
        return 1
    save_config(trial)
    print(f"通了（{time.time()-t0:.1f}s，回复：{out[:30]}）。已切换到云端 {target}，免重启，下一条复制生效。")
    print("切回本地：daycopy provider ollama")
    return 0


# ---- 集成模型下载（v1.1.4）----
RECOMMENDED_MODELS = [
    ("qwen3:0.6b", "约0.5GB", 8),
    ("qwen3:1.7b", "约1.4GB", 8),
    ("qwen3:4b", "约2.5GB", 16),
    ("qwen3:8b", "约5.2GB", 32),
]

def ram_gb():
    """本机物理内存 GB（取整），取不到回 None。"""
    try:
        if sys.platform == "win32":
            import ctypes
            class _MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = _MS()
            ms.dwLength = ctypes.sizeof(_MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                return round(ms.ullTotalPhys / (1024 ** 3))
            return None
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"],
                                 capture_output=True, text=True, timeout=3).stdout
            return round(int(out.strip()) / (1024 ** 3))
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 ** 3))
    except Exception:
        return None

def recommended_model(ram):
    if ram is None:
        return "qwen3:4b"
    if ram >= 32:
        return "qwen3:8b"
    if ram >= 16:
        return "qwen3:4b"
    return "qwen3:1.7b"

def installed_models(cfg, timeout=3):
    """本地已装模型名列表；Ollama 连不上回 None。"""
    try:
        with urllib.request.urlopen(ollama_base(cfg) + "/api/tags",
                                    timeout=timeout) as r:
            return [m["name"] for m in json.loads(r.read()).get("models", [])]
    except Exception:
        return None

def ollama_install_guide():
    if sys.platform == "darwin":
        return ("没连上本地 Ollama。先装它（二选一）：\n"
                "  官网下载：https://ollama.com/download/mac\n"
                "  或终端命令：brew install ollama\n"
                "装好打开一次，再跑 daycopy pull。")
    if sys.platform == "win32":
        return ("没连上本地 Ollama。先装它（二选一）：\n"
                "  官网下载：https://ollama.com/download/windows\n"
                "  或终端命令：winget install --id Ollama.Ollama -e\n"
                "装好打开一次，再跑 daycopy pull。")
    return ("没连上本地 Ollama。先装它：https://ollama.com/download\n"
            "装好启动服务后，再跑 daycopy pull。")

def models_cli(cfg, args, json_mode):
    """daycopy models / daycopy pull [模型名]；非本组返回 None。"""
    if not args or args[0] not in ("models", "pull"):
        return None
    ram = ram_gb()
    if args[0] == "models":
        installed = installed_models(cfg)
        rec = recommended_model(ram)
        rows = [{"name": n, "size": s, "ram_gb": g,
                 "installed": bool(installed) and n in installed,
                 "fits": ram is None or ram >= g,
                 "recommended": n == rec}
                for n, s, g in RECOMMENDED_MODELS]
        if json_mode:
            print(json.dumps({"ram_gb": ram, "current": cfg.get("model"),
                              "installed": installed,
                              "ollama_ok": installed is not None,
                              "recommended": rows},
                             ensure_ascii=False, indent=2))
        else:
            print(f"本机内存：{ram}GB" if ram else "本机内存：未知")
            if installed is None:
                print(ollama_install_guide())
            else:
                print(f"已装：{', '.join(installed) if installed else '（无）'}")
            print(f"当前模型：{cfg.get('model')}")
            print("推荐档（按内存）：")
            for r in rows:
                mark = " <- 推荐" if r["recommended"] else ""
                state = "已装" if r["installed"] else ("适合本机" if r["fits"] else "内存吃紧")
                print(f"  {r['name']:<12} {r['size']:<8} {r['ram_gb']}GB内存档  {state}{mark}")
            print(f"下载：daycopy pull {rec}（不写名字默认下推荐档）")
        return 0
    # pull
    name = args[1] if len(args) > 1 else recommended_model(ram)
    if installed_models(cfg) is None:
        print(ollama_install_guide())
        return 1
    print(f"下载 {name} ...（进度为服务端真实字节数）")
    payload = json.dumps({"name": name, "stream": True}).encode("utf-8")
    req = urllib.request.Request(
        ollama_base(cfg) + "/api/pull", data=payload,
        headers={"Content-Type": "application/json"})
    last_pct = -1
    try:
        with urllib.request.urlopen(req, timeout=3600) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if ev.get("error"):
                    raise RuntimeError(str(ev["error"]))
                total, done = ev.get("total"), ev.get("completed")
                if total and done is not None:
                    pct = int(done * 100 / total)
                    if pct != last_pct:
                        last_pct = pct
                        print(f"\r{ev.get('status','')} {done}/{total} 字节 {pct}%",
                              end="", flush=True)
                elif ev.get("status"):
                    print(f"\r{ev['status']}", end="", flush=True)
        print()
    except Exception as e:
        print(f"\n下载失败/中断：{e}。当前模型配置未改（仍 {cfg.get('model')}）。")
        return 1
    installed = installed_models(cfg) or []
    if name not in installed and not any(
            m.split(":")[0] == name.split(":")[0] for m in installed):
        print(f"下载结束但模型列表里没有 {name}，当前模型配置未改。")
        return 1
    import copy
    trial = copy.deepcopy(cfg)
    trial["model"] = name
    trial["provider"] = "ollama"
    print("验证中：真发一条小请求 ...")
    try:
        out = generate(trial, "只回复两个字：通了")
        if not out:
            raise RuntimeError("返回为空")
    except Exception as e:
        print(f"模型已下载但验证失败：{e}。当前模型配置未改。")
        return 1
    save_config(trial)
    print(f"通了（回复：{out[:30]}）。当前模型已设为 {name}（本地），免重启。")
    return 0


PROMPTS = {
    "译": "把下面这段英文翻译成自然流畅的中文。只输出中文译文，不要解释，不要保留英文原文。\n\n{text}",
    "译中英": "把下面这段中文翻译成自然流畅的英文。只输出英文译文，不要解释，不要保留中文原文。\n\n{text}",
    "总结": "总结下面内容的要点，用简洁的中文条目列出。只输出总结。\n\n{text}",
    "润色": "润色下面这段文字，保持原意和语言，表达更通顺得体。只输出润色后的文字。\n\n{text}",
    "解释": "用中文解释下面这段代码或报错：它在做什么/为什么报错、怎么处理。简洁直接。\n\n{text}",
    "答": "直接回答下面的问题，简洁准确，用中文。\n\n{text}",
}
PREFIXES = ("译", "总结", "润色", "解释", "答")

# 自动翻译排除：代码关键词行首、shell 命令行首
CODE_LINE_START = re.compile(
    r"^\s*(def|class|import|from|function|return|var|let|const|public|private|"
    r"protected|static|void|int|float|double|bool|if|else|elif|for|while|"
    r"switch|case|try|catch|throw|new|package|namespace|using|#include|"
    r"#define|SELECT|INSERT|UPDATE|DELETE|CREATE|DROP)\b")
SHELL_START = re.compile(
    r"^\s*(sudo|cd|ls|cp|mv|rm|mkdir|cat|echo|grep|sed|awk|curl|wget|git|"
    r"ssh|scp|python3?|pip3?|npm|yarn|brew|docker|kubectl|chmod|chown|"
    r"launchctl|defaults|osascript|pbcopy|pbpaste|ollama)\b")
CODE_OPERATORS = ("=>", "==", "!=", ">=", "<=", "&&", "||", "::", "->",
                  "+=", "-=", "++", "--", "/*", "*/", "</", "/>")


def parse_trigger(text):
    """返回 (动作, 正文) 或 None。支持半角/全角冒号。"""
    if not text or len(text) > 20000:
        return None
    head = text.lstrip()
    for action in PREFIXES:
        for sep in (":", "："):
            prefix = action + sep
            if head.startswith(prefix):
                body = head[len(prefix):].strip()
                if body:
                    return action, body
    return None


def is_auto_english(text):
    """无前缀自动翻译判定：只认英文散文，排除中文/代码/URL/路径/标识符/命令。

    保守策略：拿不准就不触发，宁可漏译不可误译用户正常复制的内容。
    """
    if not text:
        return False
    s = text.strip()
    if len(s) < 8 or len(s) > 20000:
        return False
    if any(ord(c) < 32 and c not in "\n\t\r" for c in s):
        return False  # NUL/控制字符：二进制误复制，不触发
    # URL / 邮箱 / 路径
    if "://" in s or re.search(r"\bwww\.\S+", s):
        return False
    if re.search(r"\S+@\S+\.\S+", s):
        return False
    if re.match(r"^(/|~/|\./|\.\./|[A-Za-z]:\\)", s):
        return False
    if "\\" in s:  # Windows 路径/转义，散文极少出现
        return False
    # 代码运算符与符号密度
    if any(op in s for op in CODE_OPERATORS):
        return False
    code_syms = sum(s.count(c) for c in "{}[]<>=+*|~^`$#@_")
    if code_syms >= 3 or code_syms / len(s) > 0.02:
        return False
    if s.count(";") >= 2 or s.count("(") >= 3:
        return False
    # shell 标志位 / 命令行首 / 代码关键词行首（任一行命中即排除）
    if re.search(r"\s--?[A-Za-z][\w-]*(\s|=|$)", s):
        return False
    for line in s.splitlines():
        if CODE_LINE_START.match(line) or SHELL_START.match(line):
            return False
        if re.match(r"^\s*(//|/\*|\*|#|>|$)\s", line):
            return False
    # 词形：至少 2 个词，绝大多数是纯字母词（容忍撇号/连字符/尾随标点）
    tokens = s.split()
    if len(tokens) < 2:
        return False  # 纯标识符/短语不触发
    word_like = 0
    ident_like = 0
    for tok in tokens:
        core = tok.strip(".,;:!?\"'()“”‘’？！，。；：")
        if re.fullmatch(r"[A-Za-z]+(?:['‘’-][A-Za-z]+)*", core):
            word_like += 1
        if "_" in tok or re.search(r"[a-z][A-Z]", tok) or \
                re.fullmatch(r"[A-Za-z]+[0-9]+[A-Za-z0-9]*", core):
            ident_like += 1
    if word_like / len(tokens) < 0.8:
        return False
    if ident_like >= 1:
        return False
    # 英文占比：英文字母须占非空白字符大头，中文出现即基本不触发
    letters = len(re.findall(r"[A-Za-z]", s))
    cjk = len(re.findall(r"[一-鿿]", s))
    digits = len(re.findall(r"[0-9]", s))
    nonspace = len(re.sub(r"\s", "", s))
    if letters < 6 or letters / nonspace < 0.65:
        return False
    if cjk > 2 or (cjk and letters / (letters + cjk) < 0.95):
        return False
    if digits / nonspace > 0.2:
        return False
    # 散文应有元音分布（防随机字母串/哈希）
    vowels = len(re.findall(r"[aeiouAEIOU]", s))
    if vowels / letters < 0.2:
        return False
    return True


def is_auto_summary(text):
    """无前缀长文自动总结判定：>=800 字符的中文/英文长文，非代码。

    优先级高于自动翻译：长英文先总结成中文要点，不整篇翻译。
    保守策略：代码/日志/数据表不触发，宁可漏不可误。
    """
    if not text:
        return False
    s = text.strip()
    if len(s) < 800 or len(s) > 20000:
        return False
    if any(ord(c) < 32 and c not in "\n\t\r" for c in s):
        return False
    # 代码运算符密度（长代码/日志/JSON）
    if any(op in s for op in CODE_OPERATORS):
        # 散文偶含单个符号可容忍，多处出现判代码
        if sum(s.count(op) for op in CODE_OPERATORS) >= 3:
            return False
    code_syms = sum(s.count(c) for c in "{}[]<>=+*|~^`$#@_\\")
    if code_syms / len(s) > 0.02:
        return False
    lines = [ln for ln in s.splitlines() if ln.strip()]
    if lines:
        code_lines = sum(1 for ln in lines
                         if CODE_LINE_START.match(ln) or SHELL_START.match(ln)
                         or re.match(r"^\s*(//|/\*|\*|#|>|$)\s", ln))
        if code_lines / len(lines) > 0.2:
            return False
        # 数据表/日志：多数行很短且含大量数字或分隔符
        short = sum(1 for ln in lines if len(ln.strip()) < 20)
        if len(lines) >= 20 and short / len(lines) > 0.8:
            return False
    # 须是文字长文：中文或英文字母占非空白字符大头
    letters = len(re.findall(r"[A-Za-z]", s))
    cjk = len(re.findall(r"[一-鿿]", s))
    nonspace = len(re.sub(r"\s", "", s))
    if (letters + cjk) / nonspace < 0.6:
        return False
    if cjk < 100 and letters < 400:
        return False
    # 散文应有句子标点
    if len(re.findall(r"[。！？.!?；;，,]", s)) < 5:
        return False
    return True



def _as_bool(v, default=True):
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        if v.strip().lower() in ("on", "true", "1", "yes"):
            return True
        if v.strip().lower() in ("off", "false", "0", "no", ""):
            return False
    if isinstance(v, (int, float)):
        return bool(v)
    return default

def load_config():
    import copy
    cfg = copy.deepcopy(DEFAULTS)  # 浅拷贝会让 api_keys 等嵌套 dict 污染 DEFAULTS
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update(data)
    except Exception:
        pass
    # 类型清洗：手改 config 写错类型不应让 daemon 崩/忙循环/开关反转
    for field in ("auto_translate", "auto_summary", "fallback_ollama"):
        cfg[field] = _as_bool(cfg.get(field), True)
    try:
        cfg["poll"] = min(10.0, max(0.05, float(cfg.get("poll"))))
    except Exception:
        cfg["poll"] = DEFAULTS["poll"]
    try:
        cfg["api_timeout"] = min(600.0, max(1.0, float(cfg.get("api_timeout"))))
    except Exception:
        cfg["api_timeout"] = DEFAULTS["api_timeout"]
    for field in ("api_keys", "api_models", "api_bases"):
        if not isinstance(cfg.get(field), dict):
            cfg[field] = {}
    for field in ("model", "ollama", "provider"):
        if not isinstance(cfg.get(field), str) or not cfg[field]:
            cfg[field] = DEFAULTS[field]
    if cfg.get("style") not in STYLES:
        cfg["style"] = "default"
    if not isinstance(cfg.get("target_lang"), str) or not cfg["target_lang"].strip():
        cfg["target_lang"] = "中文"
    return cfg

def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except Exception:
        pass

def log(msg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass

def backup_original(text):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(BACKUP_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} 原文 {len(text)} 字符 =====\n{text}\n")
    except Exception:
        pass

# ---- Win32 剪贴板（ctypes，零依赖）----
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

def _win32():
    import ctypes
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    u.GetClipboardSequenceNumber.restype = ctypes.c_uint32
    u.OpenClipboard.argtypes = [ctypes.c_void_p]
    u.GetClipboardData.restype = ctypes.c_void_p
    u.GetClipboardData.argtypes = [ctypes.c_uint]
    u.SetClipboardData.restype = ctypes.c_void_p
    u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalAlloc.restype = ctypes.c_void_p
    k.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]  # 不设 argtypes 时 64 位句柄会被截断溢出
    k.GlobalFree.restype = ctypes.c_void_p
    k.GlobalFree.argtypes = [ctypes.c_void_p]
    return ctypes, u, k

def clip_seq():
    """剪贴板序列号，变化即有新复制（比哈希轮询省）。非 Windows 返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        _, u, _ = _win32()
        return u.GetClipboardSequenceNumber()
    except Exception:
        return None

def clip_read():
    if sys.platform != "win32":
        return ""
    ctypes, u, k = _win32()
    for _ in range(10):  # 剪贴板可能被别的程序短暂占用
        if u.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return ""
    try:
        h = u.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        p = k.GlobalLock(h)
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()

def clip_write(text):
    if sys.platform != "win32":
        raise RuntimeError("clip_write 仅 Windows 可用")
    ctypes, u, k = _win32()
    data = text.encode("utf-16-le") + b"\x00\x00"
    h = k.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h:
        raise RuntimeError("GlobalAlloc 失败")
    p = k.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    k.GlobalUnlock(h)
    for _ in range(10):
        if u.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        k.GlobalFree(h)
        raise RuntimeError("OpenClipboard 失败")
    try:
        u.EmptyClipboard()
        if not u.SetClipboardData(CF_UNICODETEXT, h):
            k.GlobalFree(h)
            raise RuntimeError("SetClipboardData 失败")
    finally:
        u.CloseClipboard()

def notify(title, body):
    log(f"notify {title} {body}")
    if sys.platform == "win32":
        try:  # 托盘气泡需 pystray 图标，控制台版只记日志
            import ctypes
            ctypes.windll.user32.MessageBeep(0)
        except Exception:
            pass

def ollama_generate(cfg, prompt):
    payload = json.dumps({"model": cfg["model"], "prompt": prompt,
                          "stream": False, "think": False}).encode("utf-8")
    req = urllib.request.Request(ollama_base(cfg) + "/api/generate", data=payload,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return (data.get("response") or "").strip()

def process(cfg, action, body):
    if action == "译":
        # 目标语言默认中文：英文->中文、中文->英文互译；设了别的
        # 目标语言则一律译到该语言。风格注入提示词。判定逻辑不变。
        cjk = len(re.findall(r"[一-鿿]", body))
        letters = len(re.findall(r"[A-Za-z]", body))
        target = target_lang(cfg)
        style = STYLES[style_name(cfg)]
        if target == "中文" and cjk > letters:
            prompt = ("把下面这段中文翻译成自然流畅的英文。" + style +
                      "只输出英文译文，不要解释，不要保留中文原文。\n\n" + body)
        else:
            prompt = (f"把下面这段文字翻译成自然流畅的{target}。" + style +
                      f"只输出{target}译文，不要解释，不要保留原文。\n\n" + body)
        return generate(cfg, prompt)
    if action not in PROMPTS:
        raise ValueError(f"未知动作: {action}")
    return generate(cfg, PROMPTS[action].format(text=body))

def decide(cfg, text):
    """判定复制内容要不要处理，返回 (action, body, auto) 或 None。纯函数可单测。"""
    trig = parse_trigger(text)
    if trig:
        return trig[0], trig[1], False
    if cfg.get("auto_summary", True) and is_auto_summary(text):
        return "总结", text.strip(), True
    if cfg.get("auto_translate", True) and is_auto_english(text):
        return "译", text.strip(), True
    return None

_stop = threading.Event()

# B-05：常驻识别认托盘进程 + pid 身份校验。旧逻辑只看 daemon.pid 存活：
# 托盘启动时若已有 console daemon，托盘线程直接退出且不写 pid，console
# 退出后托盘还在、监听已死，status 却只回 running:false 看不出托盘在。
_DAEMON_EXES = {"daycopy.exe", "daycopy-tray.exe", "python.exe", "pythonw.exe"}

def _proc_image_name(pid):
    """进程映像文件名（小写），查不到返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return None
            return os.path.basename(buf.value).lower()
        finally:
            k.CloseHandle(h)
    except Exception:
        return None

def _pid_is_daemon(pid):
    """pid 存活且映像确是 DayCopy（防陈旧 pid 被别的进程复用误判）。"""
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        return _proc_image_name(pid) in _DAEMON_EXES
    try:
        os.kill(pid, 0); return True
    except OSError:
        return False

def daemon_info():
    """监听 owner（pid 文件 + 身份校验）：{pid, mode, exe} 或 None。"""
    pid, mode = None, None
    try:
        with open(PID_JSON_PATH, encoding="utf-8") as f:
            rec = json.load(f)
        pid, mode = int(rec["pid"]), rec.get("mode")
    except Exception:
        try:
            pid = int(open(PID_PATH, encoding="utf-8").read().strip())
        except Exception:
            return None
    if not _pid_is_daemon(pid):
        return None
    exe = _proc_image_name(pid) or os.path.basename(sys.executable).lower()
    if mode not in ("tray", "console"):
        mode = "tray" if exe == "daycopy-tray.exe" else "console"
    return {"pid": pid, "mode": mode, "exe": exe}

def daemon_pid():
    """常驻监听进程 pid，没在跑返回 None（兼容旧调用）。"""
    info = daemon_info()
    return info["pid"] if info else None

def _enum_tray_processes():
    """枚举 daycopy-tray.exe 进程（托盘形态无歧义；console CLI 与 daemon
    同名分不开，console 只认 pid 文件）。onefile 引导父进程与其子进程
    同名时只留子进程。"""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        from ctypes import wintypes
        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD),
                        ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", wintypes.LONG),
                        ("dwFlags", wintypes.DWORD),
                        ("szExeFile", wintypes.WCHAR * 260)]
        k = ctypes.windll.kernel32
        k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        snap = k.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return []
        rows = []
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = k.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                if entry.szExeFile.lower() == "daycopy-tray.exe" \
                        and entry.th32ProcessID != os.getpid():
                    rows.append((entry.th32ProcessID,
                                 entry.th32ParentProcessID))
                ok = k.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k.CloseHandle(snap)
        parents = {ppid for _, ppid in rows}
        return [{"pid": pid, "mode": "tray", "exe": "daycopy-tray.exe"}
                for pid, _ in rows if pid not in parents]
    except Exception:
        return []

def detect_processes():
    """全部常驻进程：托盘枚举 + pid 文件 owner（console/tray），去重。"""
    procs = _enum_tray_processes()
    info = daemon_info()
    if info and all(p["pid"] != info["pid"] for p in procs):
        procs.append(info)
    return procs

def _write_pid_files(mode):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(PID_PATH, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    with open(PID_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "mode": mode,
                   "exe": os.path.basename(sys.executable).lower(),
                   "started": int(time.time())}, f)

def _clear_pid_files():
    for path in (PID_PATH, PID_JSON_PATH):
        try:
            if path == PID_JSON_PATH:
                rec = json.load(open(path, encoding="utf-8"))
                own = int(rec["pid"]) == os.getpid()
            else:
                own = int(open(path, encoding="utf-8").read().strip()) == os.getpid()
            if own:
                os.remove(path)
        except Exception:
            pass

def daemon(mode="console", supervise=False):
    """常驻监听。supervise（托盘线程）：已有别的 owner 时等待接管，
    不再一次退出后托盘空转；console 第二实例直接报已在跑退出。"""
    while not _stop.is_set():
        info = daemon_info()
        if info and info["pid"] != os.getpid():
            if not supervise:
                print(f"DayCopy 常驻监听已在跑（pid {info['pid']}，"
                      f"{info['mode']}），不重复启动。")
                return
            _stop.wait(2)
            continue
        _write_pid_files(mode)
        try:
            _daemon_loop(mode)
        finally:
            _clear_pid_files()
        return

def _daemon_loop(mode):
    cfg = load_config()
    log(f"clipai-win daemon start mode={mode} provider={provider_name(cfg)} model={api_model(cfg)}")
    last_seq = clip_seq()
    last_hash = None
    own_hashes = set()
    while not _stop.is_set():
        try:
            cfg = load_config()
            seq = clip_seq()
            if seq is not None and seq == last_seq:
                time.sleep(cfg.get("poll", 0.5)); continue
            text = clip_read()
            last_seq = clip_seq()
            h = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if h == last_hash or h in own_hashes:
                last_hash = h
                time.sleep(cfg.get("poll", 0.5)); continue
            last_hash = h
            d = decide(cfg, text)
            if d:
                action, body, auto = d
                if auto and action == "总结":
                    backup_original(body)
                t0 = time.time()
                try:
                    result = process(cfg, action, body)
                except Exception as e:
                    log(f"error action={action} {e}"); result = None
                if result:
                    if clip_seq() != last_seq:  # 处理期间用户又复制，不覆盖
                        log("skip write: clipboard changed"); continue
                    clip_write(result)
                    record_history(action, body, result)
                    last_seq = clip_seq()
                    rh = hashlib.sha256(result.encode("utf-8")).hexdigest()
                    own_hashes.add(rh)
                    if len(own_hashes) > 100:
                        own_hashes = {rh}
                    last_hash = rh
                    log(f"done action={action} auto={auto} in={len(body)} out={len(result)} {time.time()-t0:.1f}s")
        except Exception as e:
            log(f"loop error {e}")
        time.sleep(cfg.get("poll", 0.5))

def tray():
    """托盘模式：需 pystray+Pillow，没装退回控制台 daemon。"""
    try:
        import pystray
        from PIL import Image, ImageDraw
    except ImportError:
        print("未装 pystray/Pillow，退回控制台模式（pip install pystray Pillow 可开托盘）")
        daemon(); return
    img = Image.new("RGB", (64, 64), (30, 30, 46))
    d = ImageDraw.Draw(img)
    d.ellipse([8, 8, 56, 56], outline=(137, 180, 250), width=5)
    d.text((24, 22), "译", fill=(205, 214, 244))
    def toggle(key):
        def f(icon, item):
            cfg = load_config(); cfg[key] = not cfg.get(key, True); save_config(cfg)
        return f
    def checked(key):
        return lambda item: bool(load_config().get(key, True))
    def quit_(icon, item):
        _stop.set(); icon.stop()
    menu = pystray.Menu(
        pystray.MenuItem("英文自动翻译", toggle("auto_translate"), checked=checked("auto_translate")),
        pystray.MenuItem("长文自动总结", toggle("auto_summary"), checked=checked("auto_summary")),
        pystray.MenuItem("退出", quit_))
    icon = pystray.Icon("clipai", img, "ClipAI 复制即处理", menu)
    threading.Thread(target=daemon, kwargs={"mode": "tray", "supervise": True},
                     daemon=True).start()
    icon.run()

def status():
    cfg = load_config()
    models, ok, probe_err = [], False, None
    t0 = time.time()
    try:  # 短超时探活：本机 tags 正常约 10ms，1s 已是百倍余量（B-04）
        with urllib.request.urlopen(ollama_base(cfg) + "/api/tags", timeout=1) as r:
            models = [m["name"] for m in json.loads(r.read())["models"]]
            ok = True
    except Exception as e:
        probe_err = type(e).__name__
    procs = detect_processes()
    owner = daemon_info()
    primary = owner or (procs[0] if procs else None)
    info = {"platform": sys.platform, "running": bool(procs),
            "pid": primary["pid"] if primary else None,
            "mode": primary["mode"] if primary else None,
            "listening": owner is not None, "processes": procs,
            "model": cfg["model"], "ollama": ollama_base(cfg),
            "ollama_ok": ok, "ollama_probe_ms": int((time.time() - t0) * 1000),
            "ollama_probe_error": probe_err, "models_available": models,
            "auto_translate": bool(cfg.get("auto_translate", True)),
            "auto_summary": bool(cfg.get("auto_summary", True)),
            "config": CONFIG_PATH, "style": style_name(cfg), "target_lang": target_lang(cfg),
            "history_count": len(load_history()),
            "prefixes": [p + ":" for p in PREFIXES]}
    info.update(provider_info(cfg))
    return info

def set_autostart(on):
    """注册表 HKCU Run 开机自启（托盘模式）。"""
    if sys.platform != "win32":
        return False
    import winreg
    exe = sys.executable
    if getattr(sys, "frozen", False):
        # 自启走无窗口托盘版（同目录 daycopy-tray.exe），没有才用本体
        tray_exe = os.path.join(os.path.dirname(exe), "daycopy-tray.exe")
        cmd = f'"{tray_exe if os.path.exists(tray_exe) else exe}" tray'
    else:
        cmd = f'"{exe}" "{os.path.abspath(__file__)}" tray'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion\Run",
                        0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, "DayCopy", 0, winreg.REG_SZ, cmd)
        else:
            try: winreg.DeleteValue(key, "DayCopy")
            except FileNotFoundError: pass
        try: winreg.DeleteValue(key, "ClipAI")  # 旧名残留一并清
        except FileNotFoundError: pass
    return True

HELP = """DayCopy·比翼 Windows 版 — 复制即处理（剪贴板 + Ollama，原 ClipAI）

复制英文自动翻译成中文；复制长文（>=800字）自动总结；代码/链接不触发。
前缀：译: 总结: 润色: 解释: 答:

命令：
  daycopy    --help            本帮助
  daycopy    --json status     状态（JSON）
  daycopy    daemon            控制台后台监听
  daycopy    tray              托盘模式（需 pystray+Pillow）
  daycopy    auto [on|off]     英文自动翻译开关
  daycopy    summary [on|off]  长文自动总结开关
  daycopy    model [名称]      查看/切换当前服务商的模型
  daycopy    provider [名字|list|test]  查看/切换 AI 服务商（默认本地 ollama）
  daycopy    api-key               填三方密钥（隐藏输入）；api-key clear 清除
  daycopy    api-base [地址]       三方接口地址（custom 必填）
  daycopy    fallback [on|off]     三方失败回落本地 Ollama（默认开）
  daycopy    cloud                 云端模型一条命令引导（选服务商/填密钥/验证/切换）
  daycopy    history [--json] [n]  处理历史（最近50条）；history clear 清空
  daycopy    style [名称]          翻译风格 default/formal/casual/academic/technical/simple
  daycopy    lang [名称]           目标语言（默认中文，如 lang 日文）
  daycopy    models                本地已装+按内存推荐档
  daycopy    pull [模型名]         下载本地模型（真实进度），下完自动设为当前并验证
三方预设：deepseek qwen kimi zhipu siliconflow openai openrouter custom
注意：切三方后触发文字会上传该服务商并按量计费；切回本地 provider ollama。
  daycopy    ollama [地址]     查看/切换 Ollama 地址
  daycopy    test "英文句子"   判定+翻译实测（不写剪贴板）
  daycopy    autostart [on|off] 开机自启（注册表）
配置：%APPDATA%\\ClipAI\\config.json
"""

def main(argv):
    cfg = load_config()
    if not argv or argv[0] in ("--help", "-h", "help"):
        print(HELP); return 0
    json_mode = "--json" in argv
    args = [a for a in argv if a != "--json"]
    cmd = args[0] if args else "status"
    if cmd == "daemon":
        daemon(); return 0
    if cmd == "tray":
        tray(); return 0
    if cmd == "status":
        s = status()
        print(json.dumps(s, ensure_ascii=False, indent=2) if json_mode else
              f"常驻={'跑 pid=' + str(s['pid']) + ' ' + str(s['mode']) if s['running'] else '未跑'} "
              f"监听={'是' if s['listening'] else '否'} 服务商={s['provider']} "
              f"模型={s['effective_model']} Ollama={'通' if s['ollama_ok'] else '不通'}")
        return 0
    if cmd in ("auto", "summary"):
        key = "auto_translate" if cmd == "auto" else "auto_summary"
        if len(args) > 1:
            val = args[1].lower()
            if val not in ("on", "off", "true", "false", "1", "0"):
                print(f"用法: daycopy {cmd} [on|off]"); return 2
            cfg[key] = val in ("on", "true", "1"); save_config(cfg)
        print(json.dumps({key: bool(cfg.get(key, True))}, ensure_ascii=False)
              if json_mode else f"{key}={'开' if cfg.get(key, True) else '关'}")
        return 0
    for _h in (history_cli, style_lang_cli, cloud_cli, models_cli):
        handled = _h(cfg, args, json_mode)
        if handled is not None:
            return handled
    handled = provider_cli(cfg, args, json_mode)
    if handled is not None:
        return handled
    if cmd == "model":
        if provider_name(cfg) != "ollama":
            if len(args) > 1:
                cfg.setdefault("api_models", {})[provider_name(cfg)] = args[1]
                save_config(cfg)
            print(f"{provider_name(cfg)} model={api_model(cfg)}"); return 0
        if len(args) > 1:
            cfg["model"] = args[1]; save_config(cfg)
        print(cfg["model"]); return 0
    if cmd == "ollama":
        if len(args) > 1:
            cfg["ollama"] = args[1].rstrip("/"); save_config(cfg)
        print(ollama_base(cfg)); return 0
    if cmd == "autostart":
        if len(args) > 1 and args[1].lower() not in ("on", "off", "true", "false", "1", "0"):
            print("用法: daycopy autostart [on|off]"); return 2
        on = len(args) > 1 and args[1].lower() in ("on", "true", "1")
        print("autostart", "on" if set_autostart(on) and on else "off"); return 0
    if cmd == "test":
        if len(args) < 2:
            print('用法: daycopy test "English sentence..."'); return 2
        text = args[1]
        d = decide(cfg, text)
        if not d:
            print(json.dumps({"triggered": False, "input": text}, ensure_ascii=False)
                  if json_mode else "未触发：普通复制不处理")
            return 2
        t0 = time.time()
        result = process(cfg, d[0], d[1])
        if result:
            record_history(d[0], d[1], result)
        out = {"triggered": True, "action": d[0], "auto": d[2], "input": text,
               "output": result, "seconds": round(time.time() - t0, 1),
               "provider": provider_name(cfg), "model": api_model(cfg)}
        print(json.dumps(out, ensure_ascii=False, indent=2) if json_mode else
              f"输入: {text}\n输出: {result}")
        return 0
    print(HELP); return 2

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
