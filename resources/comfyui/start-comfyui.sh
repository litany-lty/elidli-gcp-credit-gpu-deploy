#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REGION="${GCP_REGION:-asia-southeast1}"
SERVICE_NAME="${COMFY_SERVICE:-comfyui-l4}"
LOCAL_PORT="${COMFY_PORT:-8188}"
STUDIO_PORT="${STUDIO_PORT:-8180}"
IDLE_LIMIT_MIN="${COMFY_IDLE_MIN:-30}"
STATE_DIR="${HOME}/.local/state/comfyui-cloud-l4"
PID_FILE="${STATE_DIR}/proxy.pid"
STUDIO_PID_FILE="${STATE_DIR}/studio.pid"
WATCHDOG_PID_FILE="${STATE_DIR}/watchdog.pid"
LOG_FILE="${STATE_DIR}/proxy.log"
STUDIO_LOG_FILE="${STATE_DIR}/studio.log"

find_gcloud() {
  for c in "${GCLOUD_BIN:-}" "$(command -v gcloud 2>/dev/null || true)" "${HOME}/google-cloud-sdk/bin/gcloud" "/opt/homebrew/bin/gcloud" "/usr/local/bin/gcloud"; do
    if [ -n "${c}" ] && [ -x "${c}" ]; then
      echo "${c}"
      return 0
    fi
  done
  echo "[错误] 未找到 gcloud CLI，请先安装 Google Cloud SDK。" >&2
  exit 1
}


export NO_PROXY="127.0.0.1,localhost,${NO_PROXY:-}"
export no_proxy="127.0.0.1,localhost,${no_proxy:-}"

mkdir -p "${STATE_DIR}"

open_browser() {
  local url="$1"
  [ -n "${COMFY_NO_OPEN:-}" ] && return 0
  if command -v open >/dev/null 2>&1; then
    open "${url}" 2>/dev/null || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "${url}" >/dev/null 2>&1 || true
  fi
}

find_port_pids() {
  lsof -tiTCP:"$1" -sTCP:LISTEN 2>/dev/null || true
}

owned_process() {
  local pid="$1" kind="$2" cmd
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] && [[ "$pid" != 1 && "$pid" != "$$" ]] || return 1
  cmd="$(ps -p "$pid" -o command= 2>/dev/null)" || return 1
  case "$kind" in
    *watchdog.pid) [[ "$cmd" == *" - $LOCAL_PORT "* && "$cmd" == *"$SCRIPT_DIR/start-comfyui.sh"* ]] ;;
    *studio.pid) [[ "$cmd" == *"$SCRIPT_DIR/studio/server.py"* && " $cmd " == *" --port $STUDIO_PORT "* && " $cmd " == *" --comfy-port $LOCAL_PORT "* ]] ;;
    *proxy.pid) [[ "$cmd" == *"cloud-run-proxy"* || ( "$cmd" == *"gcloud"* && "$cmd" == *"run services proxy"* ) ]] &&
        [[ " $cmd " == *" --port=$LOCAL_PORT "* || " $cmd " == *" --port $LOCAL_PORT "* ]] ;;
    *) return 1 ;;
  esac
}

stop_all() {
  for pf in "${WATCHDOG_PID_FILE}" "${STUDIO_PID_FILE}" "${PID_FILE}"; do
    if [ -f "${pf}" ]; then
      p="$(cat "$pf")"
      if owned_process "$p" "$pf"; then
        kill "$p" 2>/dev/null || true
      elif [[ "$p" =~ ^[1-9][0-9]*$ ]] && kill -0 "$p" 2>/dev/null; then
        continue
      fi
      rm -f "${pf}"
    fi
  done

  local pids
  pids="$(find_port_pids "${STUDIO_PORT}")"
  if [ -n "${pids}" ]; then
    for p in ${pids}; do
      if owned_process "$p" "$STUDIO_PID_FILE"; then
        kill "${p}" 2>/dev/null || true
      fi
    done
  fi

  pids="$(find_port_pids "${LOCAL_PORT}")"
  if [ -n "${pids}" ]; then
    for p in ${pids}; do
      if owned_process "$p" "$PID_FILE"; then
        kill "${p}" 2>/dev/null || true
      fi
    done
  fi
  echo "[ComfyUI] 本地极简壳与代理已关闭，请另行确认云端实例状态。"
}

check_health() {
  curl --noproxy '*' -sf --max-time 8 "http://127.0.0.1:${LOCAL_PORT}/system_stats" >/dev/null 2>&1
}

check_studio() {
  curl --noproxy '*' -sf --max-time 3 "http://127.0.0.1:${STUDIO_PORT}/healthz" >/dev/null 2>&1
}

ensure_studio() {
  if check_studio; then
    return 0
  fi
  local spids
  spids="$(find_port_pids "${STUDIO_PORT}")"
  if [ -n "${spids}" ]; then
    for p in ${spids}; do
      if owned_process "$p" "$STUDIO_PID_FILE"; then
        kill "${p}" 2>/dev/null || true
      else
        echo "[错误] 极简网页端口 ${STUDIO_PORT} 已被占用（PID: ${p}），可用 STUDIO_PORT=8181 重试。" >&2
        exit 1
      fi
    done
  fi
  nohup python3 "${SCRIPT_DIR}/studio/server.py" \
    --port "${STUDIO_PORT}" \
    --comfy-port "${LOCAL_PORT}" </dev/null >"${STUDIO_LOG_FILE}" 2>&1 &
  echo $! > "${STUDIO_PID_FILE}"
}

watchdog_worker() {
  exec python3 - "$LOCAL_PORT" "$IDLE_LIMIT_MIN" "$SCRIPT_DIR/start-comfyui.sh" <<'PY'
import json, subprocess, sys, time, urllib.request

port = int(sys.argv[1])
idle_limit_sec = int(sys.argv[2]) * 60
script_path = sys.argv[3]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
base = f"http://127.0.0.1:{port}"

last_active = time.time()
last_hist_keys = None

while True:
    time.sleep(60)
    if subprocess.run(["lsof", f"-tiTCP:{port}", "-sTCP:LISTEN"], stdout=subprocess.DEVNULL).returncode:
        break
    try:
        with opener.open(f"{base}/queue", timeout=10) as r:
            q = json.loads(r.read().decode())
        running = len(q.get("queue_running", [])) + len(q.get("queue_pending", []))
        with opener.open(f"{base}/history?max_items=5", timeout=10) as r:
            h = json.loads(r.read().decode())
        keys = sorted(h.keys())
        if running > 0 or (last_hist_keys is not None and keys != last_hist_keys):
            last_active = time.time()
        last_hist_keys = keys
    except (OSError, ValueError, TypeError, AttributeError):
        last_active = time.time()
        continue

    if time.time() - last_active >= idle_limit_sec:
        subprocess.run([script_path, "stop"], check=False)
        break
PY
}

start_watchdog() {
  if [ -f "$WATCHDOG_PID_FILE" ] && owned_process "$(cat "$WATCHDOG_PID_FILE")" "$WATCHDOG_PID_FILE"; then
    return 0
  fi
  watchdog_worker >/dev/null 2>&1 &
  echo $! > "${WATCHDOG_PID_FILE}"
}

resolve_open_url() {
  local mode="${1:-}"
  case "${mode}" in
    simple) echo "http://127.0.0.1:${STUDIO_PORT}?mode=simple" ;;
    flow|comfy) echo "http://127.0.0.1:${STUDIO_PORT}?mode=flow" ;;
    raw) echo "http://127.0.0.1:${LOCAL_PORT}" ;;
    *) echo "http://127.0.0.1:${STUDIO_PORT}" ;;
  esac
}

ACTION="${1:-start}"
MODE_ARG="${2:-}"
case "${ACTION}" in
  stop)
    stop_all
    exit 0
    ;;
  status)
    if check_health; then
      echo "[ComfyUI] 运行中："
      echo "  - 极简 / 流程图自由切换入口：http://127.0.0.1:${STUDIO_PORT}"
      echo "  - ComfyUI 原生流程图直连：   http://127.0.0.1:${LOCAL_PORT}"
      if [ -f "$WATCHDOG_PID_FILE" ] && owned_process "$(cat "$WATCHDOG_PID_FILE")" "$WATCHDOG_PID_FILE"; then
        echo "  - 已检测到空闲守卫进程"
      else
        echo "  - 未检测到空闲守卫，请确认代理状态"
      fi
      exit 0
    else
      echo "[ComfyUI] 本机代理未连接，未核对云端实例状态"
      exit 1
    fi
    ;;
  start)
    GCLOUD_CMD="$(find_gcloud)"
    PROJECT_ID="${GCP_PROJECT:-$("${GCLOUD_CMD}" config get-value project 2>/dev/null || true)}"
    if [ -z "${PROJECT_ID}" ] || [ "${PROJECT_ID}" = "(unset)" ]; then
      echo "[错误] 未设置默认 GCP 项目，请先执行 gcloud config set project <PROJECT_ID> 或指定 GCP_PROJECT。" >&2
      exit 1
    fi
    cat <<'EOF'
================================================================================
[必读风险提示 · Gemini 订阅赠金生图环境]
1. 主账号红线：严禁生成色情(NSFW)或二次元性感擦边内容（易触发未成年误判连坐封禁主号），负向词禁写 loli。
2. 计费提醒：活跃期约 $1.19/小时（优先扣赠金，超额扣卡）；30 分钟无新出图自动断连，画完建议执行 stop。
3. 无痕内存：未挂载云存储桶，容器缩零即销毁全部云端图片，满意作品请点击「下载」或右键保存到本地电脑。
================================================================================
EOF
    ensure_studio
    TARGET_URL="$(resolve_open_url "${MODE_ARG}")"

    if check_health; then
      echo "[ComfyUI] 服务已就绪：${TARGET_URL}（顶栏可自由切换「极简 / 流程图」）"
      start_watchdog
      open_browser "${TARGET_URL}"
      exit 0
    fi

    pids="$(find_port_pids "${LOCAL_PORT}")"
    if [ -n "${pids}" ]; then
      for p in ${pids}; do
        if owned_process "$p" "$PID_FILE"; then
          kill "${p}" 2>/dev/null || true
        else
          echo "[错误] 端口 ${LOCAL_PORT} 已被其他本地程序占用（PID: ${p}），可用 COMFY_PORT=8189 重试。" >&2
          exit 1
        fi
      done
    fi

    echo "[ComfyUI] 正在启动本机 IAM 安全代理（端口 ${LOCAL_PORT}）与双模式极简壳（端口 ${STUDIO_PORT}）..."
    nohup "${GCLOUD_CMD}" run services proxy "${SERVICE_NAME}" \
      --project="${PROJECT_ID}" \
      --region="${REGION}" \
      --port="${LOCAL_PORT}" \
      --quiet </dev/null >"${LOG_FILE}" 2>&1 &
    echo $! > "${PID_FILE}"

    echo "[ComfyUI] 正在唤醒 ${REGION} NVIDIA L4（24GB 显存）实例（冷启动约 15～45 秒）..."
    for _ in {1..45}; do
      if curl --noproxy '*' -sf --max-time 20 "http://127.0.0.1:${LOCAL_PORT}/system_stats" >/dev/null 2>&1; then
        start_watchdog
        echo "[ComfyUI] 就绪！工作台入口：${TARGET_URL}（顶栏一键切换「极简 / 流程图」）"
        echo "[防烧钱守卫] 已开启：连续 ${IDLE_LIMIT_MIN} 分钟无出图将自动断开代理，让云端显卡缩容归零。"
        open_browser "${TARGET_URL}"
        exit 0
      fi
      sleep 2
    done

    start_watchdog
    echo "[警告] 代理已启动但云端仍在唤醒中，请稍候访问 ${TARGET_URL} 或查看 ${LOG_FILE}"
    ;;
  *)
    echo "用法: $0 [start|stop|status] [simple|flow|raw]"
    exit 2
    ;;
esac
