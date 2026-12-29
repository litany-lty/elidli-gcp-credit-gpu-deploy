#!/usr/bin/env python3
"""
gpu_ctl.py — Dedicated helper for Gemini subscribers deploying stateless ComfyUI on Cloud Run L4.
Subcommands:
  audit        Inspect gcloud account, project, custom OAuth JWT aud, APIs, and deployed ComfyUI L4 service.
  init         Scaffold a clean stateless ComfyUI Cloud Run L4 directory.
  stage-model  Download a HuggingFace checkpoint cloud-to-cloud into a temporary GCS staging bucket.
  proxy        Start / stop / status local authenticated 127.0.0.1:8188 proxy with Clash isolation & 30m idle guard.
"""

import argparse
import base64
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

RISK_BANNER = """================================================================================
[必读风险提示 · Gemini 订阅赠金生图环境]
1. 主账号封号红线：严禁生成色情露骨(NSFW)或二次元性感擦边内容（极易触发欧美云端未成年误判，
   导致 Gmail / Drive / Gemini 订阅与 Antigravity 主账号连坐封禁）；负向词禁写 loli 等高敏词。
2. 计费与防空烧：活跃期约 $1.19/小时 + 镜像静态存储约 $1.25/月（优先扣赠金，超额扣绑定的卡）；
   已开 30 分钟无新出图自动断连守卫，用完建议主动执行 stop 立即归零停费。
3. 无痕内存不留盘：未挂载任何云存储桶，容器缩零关闭后云端图片立即销毁，满意图请当场右键存本地。
================================================================================"""

SUPPORTED_L4_REGIONS = {
    "asia-southeast1",
    "us-central1",
    "us-east4",
    "europe-west1",
    "europe-west4",
}
REQUIRED_APIS = [
    "run.googleapis.com",
    "cloudbuild.googleapis.com",
    "artifactregistry.googleapis.com",
    "storage.googleapis.com",
]
DEFAULT_GCLOUD_CANDIDATES = [
    shutil.which("gcloud"),
    os.path.expanduser("~/google-cloud-sdk/bin/gcloud"),
    "/opt/homebrew/bin/gcloud",
    "/usr/local/bin/gcloud",
]
STANDARD_GCLOUD_AUDS = {"32555940559.apps.googleusercontent.com"}


def find_gcloud() -> str:
    for c in DEFAULT_GCLOUD_CANDIDATES:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    raise RuntimeError("gcloud binary not found. Install Google Cloud SDK first.")


def run_gcloud(args_list: list[str], check: bool = True) -> subprocess.CompletedProcess:
    gcloud = find_gcloud()
    env = dict(os.environ)
    env.setdefault(
        "CLOUDSDK_METRICS_REQUEST_ATTRIBUTION",
        "agent-skills/1.0 (skill:gcloud; plugin:google-cloud-developer)",
    )
    return subprocess.run(
        [gcloud, *args_list, "--quiet"],
        env=env,
        text=True,
        capture_output=True,
        check=check,
    )


def get_default_project(explicit: str | None) -> str:
    if explicit:
        return explicit
    cp = run_gcloud(["config", "get-value", "project"], check=False)
    proj = cp.stdout.strip()
    if not proj or proj == "(unset)":
        raise RuntimeError("No GCP project specified and gcloud default project is unset.")
    return proj


def inspect_identity_token_aud() -> dict:
    cp = run_gcloud(["auth", "print-identity-token"], check=False)
    if cp.returncode != 0 or not cp.stdout.strip():
        return {"ok": False, "error": cp.stderr.strip() or "Failed to mint identity token"}
    parts = cp.stdout.strip().split(".")
    if len(parts) != 3:
        return {"ok": False, "error": "Unexpected token format"}
    pad = parts[1] + "=" * (-len(parts[1]) % 4)
    payload = json.loads(base64.urlsafe_b64decode(pad))
    aud = payload.get("aud", "")
    return {
        "ok": True,
        "jwt_aud": aud,
        "needs_custom_audience": bool(aud and aud not in STANDARD_GCLOUD_AUDS),
    }


def cmd_audit(ns: argparse.Namespace) -> int:
    print(RISK_BANNER, file=sys.stderr)
    project = get_default_project(ns.project)
    acct = run_gcloud(["auth", "list", "--filter=status:ACTIVE", "--format=value(account)"], check=False).stdout.strip()
    enabled_raw = run_gcloud(
        ["services", "list", "--enabled", f"--project={project}", "--format=value(config.name)", "--limit=200"],
        check=False,
    ).stdout.splitlines()
    enabled = set(x.strip() for x in enabled_raw if x.strip())
    missing_apis = [a for a in REQUIRED_APIS if a not in enabled]
    tok_info = inspect_identity_token_aud()

    services = []
    if "run.googleapis.com" in enabled:
        sr = run_gcloud(
            [
                "run",
                "services",
                "list",
                f"--project={project}",
                f"--region={ns.region}",
                "--format=json(metadata.name,status.url,spec.template.spec.containers[0].resources.limits)",
                "--limit=20",
            ],
            check=False,
        )
        if sr.returncode == 0 and sr.stdout.strip():
            try:
                services = json.loads(sr.stdout)
            except Exception:
                services = []

    buckets = run_gcloud(["storage", "ls", "--buckets", f"--project={project}"], check=False).stdout.splitlines()
    print(
        json.dumps(
            {
                "ok": True,
                "account": acct,
                "project": project,
                "region": ns.region,
                "region_supports_l4": ns.region in SUPPORTED_L4_REGIONS,
                "missing_apis": missing_apis,
                "token_audience": tok_info,
                "existing_services": services,
                "existing_buckets": [b.strip() for b in buckets if b.strip()],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_init(ns: argparse.Namespace) -> int:
    print(RISK_BANNER, file=sys.stderr)
    skill_root = pathlib.Path(__file__).resolve().parent.parent
    src_dir = skill_root / "resources" / "comfyui"
    target_dir = pathlib.Path(ns.dir).expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    for item in src_dir.iterdir():
        dest = target_dir / item.name
        if item.is_dir():
            shutil.copytree(item, dest, dirs_exist_ok=True)
            copied.append(str(dest))
        elif item.is_file() and (ns.overwrite or not dest.exists()):
            shutil.copy2(item, dest)
            if dest.suffix == ".sh":
                dest.chmod(0o755)
            copied.append(str(dest))
    print(json.dumps({"ok": True, "target_dir": str(target_dir), "files": copied}, ensure_ascii=False, indent=2))
    return 0


def cmd_stage_model(ns: argparse.Namespace) -> int:
    print(RISK_BANNER, file=sys.stderr)
    project = get_default_project(ns.project)
    bucket = ns.bucket.rstrip("/")
    dest = ns.dest.lstrip("/")
    yaml_content = f"""steps:
  - name: 'gcr.io/google.com/cloudsdktool/cloud-sdk:slim'
    entrypoint: 'bash'
    args:
      - '-c'
      - |
        set -euo pipefail
        if gcloud storage ls "{bucket}/{dest}" >/dev/null 2>&1; then
          echo "Already staged: {bucket}/{dest}"
          exit 0
        fi
        curl -fL --retry 3 -o /workspace/model.safetensors "{ns.url}"
        gcloud storage cp /workspace/model.safetensors "{bucket}/{dest}"
        rm -f /workspace/model.safetensors
        gcloud storage ls -l "{bucket}/{dest}"
timeout: 1800s
options:
  machineType: 'E2_HIGHCPU_8'
  diskSizeGb: 100
"""
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as tf:
        tf.write(yaml_content)
        cfg_path = tf.name
    try:
        gcloud = find_gcloud()
        env = dict(os.environ, CLOUDSDK_METRICS_REQUEST_ATTRIBUTION="agent-skills/1.0 (skill:gcloud; plugin:google-cloud-developer)")
        return subprocess.call([gcloud, "builds", "submit", "--no-source", f"--config={cfg_path}", f"--project={project}", "--quiet"], env=env)
    finally:
        os.unlink(cfg_path)


def port_pids(port: int) -> list[int]:
    cp = subprocess.run(["lsof", f"-tiTCP:{port}", "-sTCP:LISTEN"], text=True, capture_output=True, check=False)
    return [int(x) for x in cp.stdout.split() if x.strip().isdigit()]


def _command(pid: int) -> str:
    if pid <= 1 or pid == os.getpid():
        return ""
    cp = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                        text=True, capture_output=True, check=False)
    return cp.stdout.strip() if cp.returncode == 0 else ""


def _port_arg(command: str, opt: str, port: int) -> bool:
    return bool(re.search(rf"(?:^|\s){opt}(?:=|\s+){port}(?:\s|$)", command))


def is_proxy_pid(pid: int, port: int) -> bool:
    cmd = _command(pid)
    return (("cloud-run-proxy" in cmd or ("gcloud" in cmd and "run services proxy" in cmd))
            and _port_arg(cmd, "--port", port))


def is_studio_pid(pid: int, port: int, proxy: int) -> bool:
    cmd = _command(pid)
    script = pathlib.Path(__file__).resolve().parents[1] / "resources/comfyui/studio/server.py"
    return (str(script) in cmd and _port_arg(cmd, "--port", port)
            and _port_arg(cmd, "--comfy-port", proxy))


def is_watchdog_pid(pid: int, port: int) -> bool:
    cmd = _command(pid)
    return (str(pathlib.Path(__file__).resolve()) in cmd and "proxy watchdog-loop" in cmd
            and _port_arg(cmd, "--port", port))


def check_local_health(port: int, path: str = "/system_stats") -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}{path}", timeout=8) as r:
            return 200 <= r.status < 400
    except Exception:
        return False


def cmd_proxy(ns: argparse.Namespace) -> int:
    os.environ["NO_PROXY"] = f"127.0.0.1,localhost,{os.environ.get('NO_PROXY', '')}".strip(",")
    os.environ["no_proxy"] = os.environ["NO_PROXY"]

    if not (0 < ns.port <= 65535 and 0 <= ns.studio_port <= 65535 and ns.port != ns.studio_port):
        raise SystemExit("Invalid or overlapping proxy and studio ports.")
    skill_root = pathlib.Path(__file__).resolve().parent.parent
    studio_script = skill_root / "resources" / "comfyui" / "studio" / "server.py"

    state_dir = pathlib.Path.home() / ".local" / "state" / "elidli-gcp-credit-gpu-deploy" / f"port-{ns.port}"
    state_dir.mkdir(parents=True, exist_ok=True)
    pid_file = state_dir / "proxy.pid"
    studio_pid_file = state_dir / "studio.pid"
    wd_file = state_dir / "watchdog.pid"
    log_file = state_dir / "proxy.log"
    studio_log_file = state_dir / "studio.log"

    def stop_all():
        # PID files outlive crashes. Confirm command and port before signalling.
        stopped = set()

        def stop_if_owned(pid, matches):
            if pid not in stopped and pid > 1 and pid != os.getpid() and matches(pid):
                try:
                    os.kill(pid, 15)
                except ProcessLookupError:
                    pass
                stopped.add(pid)

        def studio(pid):
            return is_studio_pid(pid, ns.studio_port, ns.port)

        def proxy(pid):
            return is_proxy_pid(pid, ns.port)

        for pf, check in ((wd_file, lambda pid: is_watchdog_pid(pid, ns.port)),
                          (studio_pid_file, studio), (pid_file, proxy)):
            if pf.is_file():
                try:
                    pid = int(pf.read_text().strip())
                except (ValueError, FileNotFoundError):
                    pid = -1
                stop_if_owned(pid, check)
                pf.unlink(missing_ok=True)
        if ns.studio_port > 0:
            for pid in port_pids(ns.studio_port):
                stop_if_owned(pid, studio)
        for pid in port_pids(ns.port):
            stop_if_owned(pid, proxy)

    if ns.action == "stop":
        stop_all()
        print(json.dumps({"ok": True, "status": "stopped", "port": ns.port, "studio_port": ns.studio_port}, ensure_ascii=False))
        return 0

    if ns.action == "status":
        try:
            watchdog_running = is_watchdog_pid(int(wd_file.read_text().strip()), ns.port)
        except (OSError, ValueError):
            watchdog_running = False
        alive = check_local_health(ns.port)
        studio_alive = check_local_health(ns.studio_port, "/healthz") if ns.studio_port > 0 else False
        print(
            json.dumps(
                {
                    "ok": True,
                    "running": alive,
                    "watchdog_running": watchdog_running,
                    "studio_running": studio_alive,
                    "studio_url": f"http://127.0.0.1:{ns.studio_port}" if ns.studio_port > 0 else None,
                    "comfy_url": f"http://127.0.0.1:{ns.port}",
                    "idle_min": ns.idle_min,
                },
                ensure_ascii=False,
            )
        )
        return 0 if alive else 1

    if ns.action == "watchdog-loop":
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = f"http://127.0.0.1:{ns.port}"
        last_active = time.time()
        last_keys = None
        while True:
            time.sleep(60)
            if not port_pids(ns.port):
                break
            try:
                with opener.open(f"{base}/queue", timeout=10) as r:
                    q = json.loads(r.read().decode())
                running = len(q.get("queue_running", [])) + len(q.get("queue_pending", []))
                with opener.open(f"{base}/history?max_items=5", timeout=10) as r:
                    h = json.loads(r.read().decode())
                keys = sorted(h.keys())
                if running > 0 or (last_keys is not None and keys != last_keys):
                    last_active = time.time()
                last_keys = keys
            except (OSError, ValueError, TypeError, AttributeError):
                # A single timeout is not proof of idleness or a reason to retire.
                last_active = time.time()
                continue
            if time.time() - last_active >= ns.idle_min * 60:
                stop_all()
                break
        return 0

    print(RISK_BANNER, file=sys.stderr)
    project = get_default_project(ns.project)

    if ns.studio_port > 0 and studio_script.is_file() and not check_local_health(ns.studio_port, "/healthz"):
        for p in port_pids(ns.studio_port):
            if is_studio_pid(p, ns.studio_port, ns.port):
                os.kill(p, 15)
            else:
                raise RuntimeError(f"Studio port {ns.studio_port} is already occupied by non-studio PID {p}.")
        with open(studio_log_file, "ab") as slf:
            sproc = subprocess.Popen(
                [sys.executable, str(studio_script), "--port", str(ns.studio_port), "--comfy-port", str(ns.port)],
                stdout=slf,
                stderr=slf,
                start_new_session=True,
            )
        studio_pid_file.write_text(str(sproc.pid))

    if not check_local_health(ns.port):
        for p in port_pids(ns.port):
            if is_proxy_pid(p, ns.port):
                os.kill(p, 15)
            else:
                raise RuntimeError(f"Port {ns.port} is already occupied by non-proxy PID {p}.")
        gcloud = find_gcloud()
        with open(log_file, "ab") as lf:
            proc = subprocess.Popen(
                [gcloud, "run", "services", "proxy", ns.service, f"--project={project}", f"--region={ns.region}", f"--port={ns.port}", "--quiet"],
                stdout=lf,
                stderr=lf,
                start_new_session=True,
            )
        pid_file.write_text(str(proc.pid))
        for _ in range(45):
            if check_local_health(ns.port):
                break
            time.sleep(2)

    if ns.idle_min > 0:
        need_wd = True
        if wd_file.is_file():
            try:
                need_wd = not is_watchdog_pid(int(wd_file.read_text().strip()), ns.port)
            except Exception:
                need_wd = True
        if need_wd:
            wd = subprocess.Popen(
                [
                    sys.executable,
                    str(pathlib.Path(__file__).resolve()),
                    "proxy",
                    "watchdog-loop",
                    f"--port={ns.port}",
                    f"--studio-port={ns.studio_port}",
                    f"--idle-min={ns.idle_min}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            wd_file.write_text(str(wd.pid))

    alive = check_local_health(ns.port)
    print(
        json.dumps(
            {
                "ok": alive,
                "studio_url": f"http://127.0.0.1:{ns.studio_port}" if ns.studio_port > 0 else None,
                "comfy_url": f"http://127.0.0.1:{ns.port}",
                "idle_watchdog_min": ns.idle_min,
                "log": str(log_file),
            },
            ensure_ascii=False,
        )
    )
    return 0 if alive else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Stateless Cloud Run L4 ComfyUI helper for Gemini subscribers")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_audit = sub.add_parser("audit")
    p_audit.add_argument("--project", default=None)
    p_audit.add_argument("--region", default="asia-southeast1")
    p_audit.set_defaults(func=cmd_audit)

    p_init = sub.add_parser("init")
    p_init.add_argument("--dir", required=True)
    p_init.add_argument("--overwrite", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_stage = sub.add_parser("stage-model")
    p_stage.add_argument("--project", default=None)
    p_stage.add_argument("--bucket", required=True)
    p_stage.add_argument("--url", required=True)
    p_stage.add_argument("--dest", required=True)
    p_stage.set_defaults(func=cmd_stage_model)

    p_prx = sub.add_parser("proxy")
    p_prx.add_argument("action", choices=["start", "stop", "status", "watchdog-loop"])
    p_prx.add_argument("--service", default="comfyui-l4")
    p_prx.add_argument("--project", default=None)
    p_prx.add_argument("--region", default="asia-southeast1")
    p_prx.add_argument("--port", type=int, default=8188)
    p_prx.add_argument("--studio-port", type=int, default=8180)
    p_prx.add_argument("--idle-min", type=int, default=30)
    p_prx.set_defaults(func=cmd_proxy)

    ns = ap.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    sys.exit(main())
