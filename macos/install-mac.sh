#!/bin/bash
# ClipAI macOS 一键安装：Ollama + qwen3:4b 本地模型 + clipai 监听自启
# 用法：bash install-mac.sh [--model qwen3:4b] [--skip-test] [--cloud]
# --cloud：跳过 Ollama/模型下载，只装本体，装完跑 ~/bin/clipai cloud 选云端服务商
# 幂等：重复运行不会重复下载已装的 Ollama / 已拉的模型，只补齐缺失项。
set -u

MODEL="qwen3:4b"
SKIP_TEST=0
CLOUD=0
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL="${2:-}"; shift 2 ;;
    --skip-test) SKIP_TEST=1; shift ;;
    --cloud) CLOUD=1; SKIP_TEST=1; shift ;;
    -h|--help)
      echo "用法: bash install-mac.sh [--model 模型名] [--skip-test] [--cloud]"
      echo "--cloud 跳过本地模型下载，装完跑 ~/bin/clipai cloud 选云端服务商"
      echo "默认模型 qwen3:4b（约2.5GB，普通 Mac 可跑）；内存16GB以上可试 qwen3:8b"
      exit 0 ;;
    *) echo "未知参数: $1（--help 看用法）"; exit 2 ;;
  esac
done
[ -n "$MODEL" ] || { echo "❌ --model 后面要写模型名，如 qwen3:4b"; exit 2; }

# 本地 Ollama 直连，绕过系统代理（代理会把 localhost 绕走）
export no_proxy="localhost,127.0.0.1${no_proxy:+,$no_proxy}"
export NO_PROXY="$no_proxy"
OLLAMA_API="http://127.0.0.1:11434"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

say()  { printf '\n==> %s\n' "$1"; }
ok()   { printf '✅ %s\n' "$1"; }
warn() { printf '⚠️  %s\n' "$1"; }
die()  { printf '❌ %s\n' "$1"; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "这是 macOS 脚本，Windows 请双击 install-windows.bat"
command -v python3 >/dev/null 2>&1 || die "没找到 python3：请先在终端运行 xcode-select --install，装完再跑本脚本"
python3 --version >/dev/null 2>&1 || die "python3 还不能用：请先在终端运行 xcode-select --install，装完再跑本脚本"
PYTHON3="$(command -v python3)"

if [ "$CLOUD" = "1" ]; then
  say "云端模式：跳过 Ollama 与模型下载，只装本体"
else
# ---------- 1. Ollama ----------
say "第1步：检查 Ollama"
find_ollama() {
  if command -v ollama >/dev/null 2>&1; then command -v ollama; return; fi
  for p in /Applications/Ollama.app/Contents/Resources/ollama \
           "$HOME/Applications/Ollama.app/Contents/Resources/ollama" \
           /usr/local/bin/ollama /opt/homebrew/bin/ollama; do
    [ -x "$p" ] && { echo "$p"; return; }
  done
}
OLLAMA_BIN="$(find_ollama || true)"
if [ -n "$OLLAMA_BIN" ]; then
  ok "Ollama 已装：$OLLAMA_BIN"
else
  say "没装 Ollama，从官网下载安装（ollama.com，约几百 MB）…"
  TMPZIP="$(mktemp -d)/Ollama-darwin.zip"
  curl -fL --progress-bar "https://ollama.com/download/Ollama-darwin.zip" -o "$TMPZIP" \
    || die "下载失败：检查网络后重跑本脚本（已下载部分不影响），或手动去 ollama.com 下载安装"
  DEST="/Applications"
  [ -w "$DEST" ] || DEST="$HOME/Applications"
  mkdir -p "$DEST"
  ditto -x -k "$TMPZIP" "$DEST" || die "解压失败，请手动去 ollama.com 下载安装后重跑本脚本"
  xattr -dr com.apple.quarantine "$DEST/Ollama.app" 2>/dev/null || true
  OLLAMA_BIN="$(find_ollama || true)"
  [ -n "$OLLAMA_BIN" ] || die "Ollama 装完没找到程序，请手动打开一次 Ollama 后重跑本脚本"
  ok "Ollama 安装完成：$OLLAMA_BIN"
fi

# ---------- 2. 启动 Ollama 服务 ----------
say "第2步：启动 Ollama 服务"
api_up() { curl -s --noproxy '*' --max-time 3 "$OLLAMA_API/api/version" >/dev/null 2>&1; }
if api_up; then
  ok "Ollama 服务已在运行"
else
  if [ -d /Applications/Ollama.app ]; then open -a Ollama 2>/dev/null || true
  elif [ -d "$HOME/Applications/Ollama.app" ]; then open "$HOME/Applications/Ollama.app" 2>/dev/null || true
  fi
  for i in $(seq 1 15); do api_up && break; sleep 2; done
  if ! api_up; then
    warn "图形版没起来，改后台启动 ollama serve…"
    mkdir -p "$HOME/Library/Logs"
    nohup "$OLLAMA_BIN" serve >>"$HOME/Library/Logs/ollama-serve.log" 2>&1 &
    for i in $(seq 1 15); do api_up && break; sleep 2; done
  fi
  api_up || die "Ollama 服务启动失败：手动打开 Ollama App 后重跑本脚本"
  ok "Ollama 服务已启动"
fi

# ---------- 3. 下载模型 ----------
say "第3步：下载模型 $MODEL（已有则跳过）"
model_present() {
  curl -s --noproxy '*' --max-time 5 "$OLLAMA_API/api/tags" 2>/dev/null \
    | MODEL="$MODEL" "$PYTHON3" -c 'import json,os,sys
try: names=[m["name"] for m in json.load(sys.stdin).get("models",[])]
except Exception: names=[]
want=os.environ["MODEL"]; base=want.split(":")[0]
sys.exit(0 if want in names or (":" not in want and any(n.split(":")[0]==base for n in names)) else 1)'
}
if model_present; then
  ok "模型 $MODEL 已下载，跳过"
else
  echo "开始拉取（qwen3:4b 约2.5GB，网速决定时长，断了重跑本脚本可续）…"
  "$OLLAMA_BIN" pull "$MODEL" || "$OLLAMA_BIN" pull "$MODEL" \
    || die "模型下载失败：检查网络后重跑本脚本即可续拉"
  model_present || die "模型拉完但列表里没有 $MODEL，请重跑本脚本"
  ok "模型 $MODEL 下载完成"
fi

fi

# ---------- 4. 安装 clipai 监听 ----------
say "第4步：安装 ClipAI 监听（复制英文自动翻译）"
SRC=""
for c in "${CLIPAI_SRC:-}" "$SCRIPT_DIR/clipai.py" "$SCRIPT_DIR/macbook/clipai" "$SCRIPT_DIR/clipai"; do
  [ -n "$c" ] && [ -f "$c" ] && { SRC="$c"; break; }
done
[ -n "$SRC" ] || die "没找到 clipai 程序文件：请把本脚本放在 ClipAI 项目文件夹里运行（同目录应有 macbook/clipai）"

mkdir -p "$HOME/bin" "$HOME/.config/clipai" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
if [ -f "$HOME/bin/clipai" ] && ! cmp -s "$SRC" "$HOME/bin/clipai"; then
  cp "$HOME/bin/clipai" "$HOME/bin/clipai.bak-$(date +%Y%m%d%H%M%S)"
  warn "旧版 clipai 已备份到 ~/bin/clipai.bak-*"
fi
cp "$SRC" "$HOME/bin/clipai"
chmod +x "$HOME/bin/clipai"
xattr -d com.apple.quarantine "$HOME/bin/clipai" 2>/dev/null || true

# 配置：保留已有设置，只更新模型/地址/开关
MODEL="$MODEL" "$PYTHON3" - <<'PY'
import json, os
p = os.path.expanduser("~/.config/clipai/config.json")
cfg = {}
try:
    with open(p, encoding="utf-8") as f: cfg = json.load(f)
except Exception: pass
cfg.update({"model": os.environ["MODEL"], "ollama": "http://127.0.0.1:11434",
            "poll": cfg.get("poll", 0.5), "auto_translate": True})
os.makedirs(os.path.dirname(p), exist_ok=True)
with open(p, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False)
print("配置已写:", p, cfg)
PY

PLIST="$HOME/Library/LaunchAgents/com.daycopy.app.plist"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.daycopy.app</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON3</string>
    <string>$HOME/bin/clipai</string>
    <string>daemon</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>no_proxy</key><string>localhost,127.0.0.1</string>
    <key>NO_PROXY</key><string>localhost,127.0.0.1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/clipai-daemon.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/clipai-daemon.log</string>
</dict>
</plist>
EOF
xattr -d com.apple.quarantine "$PLIST" 2>/dev/null || true
launchctl bootout "gui/$(id -u)/com.daycopy.app" 2>/dev/null || true
if launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null; then
  ok "监听已启动并设为开机自启"
elif launchctl load -w "$PLIST" 2>/dev/null; then
  ok "监听已启动并设为开机自启（旧式加载）"
else
  warn "自启加载失败，先后台启动监听；重启电脑后若没自动跑，手动执行：python3 ~/bin/clipai daemon"
  nohup "$PYTHON3" "$HOME/bin/clipai" daemon >>"$HOME/Library/Logs/clipai-daemon.log" 2>&1 &
fi
sleep 1
"$PYTHON3" "$HOME/bin/clipai" --json status || true

# ---------- 5. 实测翻译 ----------
if [ "$SKIP_TEST" = "1" ]; then
  warn "已跳过实测（--skip-test）"
else
  say "第5步：实测翻译（首次要加载模型，可能等十几秒）"
  SAVED_CLIP="$(pbpaste 2>/dev/null || true)"
  "$PYTHON3" "$HOME/bin/clipai" test "The new library opens next Monday and students can borrow books with their campus cards." &
  TEST_PID=$!
  TEST_OK=1
  for i in $(seq 1 60); do
    kill -0 "$TEST_PID" 2>/dev/null || { wait "$TEST_PID"; TEST_OK=$?; break; }
    sleep 2
  done
  if kill -0 "$TEST_PID" 2>/dev/null; then kill "$TEST_PID" 2>/dev/null; TEST_OK=1; warn "实测超时（120秒），监听可能没起来"; fi
  if [ "$TEST_OK" = "0" ]; then
    ok "实测通过：复制英文，粘贴就是中文"
  else
    warn "实测没通过：看日志 ~/Library/Logs/clipai.log，或手动试 clipai test \"译:hello world\""
  fi
  printf '%s' "$SAVED_CLIP" | pbcopy 2>/dev/null || true
fi

cat <<EOF

🎉 ClipAI 装好了！
用法：任意地方复制一句英文，等1-2秒，粘贴就是中文。
     复制「提醒:明天下午3点开会」建提醒；前缀 译:/总结:/润色:/解释:/答: 也能用。
开关：~/bin/clipai auto off 关闭自动翻译，auto on 打开
状态：~/bin/clipai --json status
模型：$MODEL（本机 Ollama，内容不外传）
EOF
if [ "$CLOUD" = "1" ]; then
  echo "下一步：运行 ~/bin/clipai cloud，选云端服务商、填密钥、验证通过即切换。"
fi
