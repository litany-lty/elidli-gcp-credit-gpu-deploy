#!/usr/bin/env python3
"""
Local dual-mode Studio shell for stateless Cloud Run L4 ComfyUI.
Binds strictly to 127.0.0.1 and bridges to the local authenticated ComfyUI proxy (127.0.0.1:8188).
"""

import argparse
import datetime
import http.server
import json
import pathlib
import random
import re
import socketserver
import sys
import urllib.error
import urllib.parse
import urllib.request

STATIC_DIR = pathlib.Path(__file__).resolve().parent
DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# Local compliance boundary: block high-risk tokens before any request leaves localhost.
FORBIDDEN_RE = re.compile(
    r"(?:\b(?:nsfw|nude|naked|explicit|hentai|porn|pornography|erotic|sex|loli|lolicon|shota|shotacon|underage)\b"
    r"|裸体|全裸|色情|露点|淫秽|幼女|萝莉色情)",
    re.IGNORECASE,
)

XL_POSITIVE_SUFFIX = "rating: general, safe, masterpiece, high score, great score, absurdres"
XL_NEGATIVE = (
    "child, kid, underage, childish, babyface, nsfw, explicit, nude, naked, "
    "revealing clothes, cleavage, underwear, swimsuit, lowres, bad anatomy, "
    "bad hands, text, error, missing finger, extra digits, fewer digits, cropped, "
    "worst quality, low quality, low score, bad score, average score, signature, "
    "watermark, username, blurry"
)
SD15_POSITIVE_SUFFIX = "high quality, detailed, clean composition, safe"
SD15_NEGATIVE = (
    "child, kid, underage, nsfw, explicit, nude, naked, revealing clothes, "
    "lowres, blurry, bad anatomy, bad hands, watermark, text, signature, worst quality"
)

RATIOS_XL = {
    "2:3": (832, 1216),
    "1:1": (1024, 1024),
    "3:2": (1216, 832),
}
RATIOS_SD15 = {
    "2:3": (512, 768),
    "1:1": (512, 512),
    "3:2": (768, 512),
}


def is_sdxl_checkpoint(ckpt_name: str) -> bool:
    low = ckpt_name.lower()
    return "xl" in low or "animagine" in low or "illustrious" in low or "pony" in low


def build_prompt_graph(user_prompt: str, ratio: str, checkpoint: str, seed: int) -> tuple[dict, int, int]:
    sdxl = is_sdxl_checkpoint(checkpoint)
    dims = (RATIOS_XL if sdxl else RATIOS_SD15).get(ratio, (832, 1216) if sdxl else (512, 768))
    width, height = dims

    clean_prompt = user_prompt.strip().rstrip(",")
    pos_suffix = XL_POSITIVE_SUFFIX if sdxl else SD15_POSITIVE_SUFFIX
    positive = f"{clean_prompt}, {pos_suffix}" if pos_suffix not in clean_prompt.lower() else clean_prompt
    negative = XL_NEGATIVE if sdxl else SD15_NEGATIVE

    steps = 28 if sdxl else 24
    cfg = 5.0 if sdxl else 7.0
    sampler = "euler_ancestral" if sdxl else "euler"

    graph = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": checkpoint},
        },
        "2": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 1], "text": positive},
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 1], "text": negative},
        },
        "4": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        },
        "5": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0],
                "positive": ["2", 0],
                "negative": ["3", 0],
                "latent_image": ["4", 0],
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": sampler,
                "scheduler": "normal",
                "denoise": 1.0,
            },
        },
        "6": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["5", 0], "vae": ["1", 2]},
        },
        "7": {
            "class_type": "SaveImage",
            "inputs": {"images": ["6", 0], "filename_prefix": "Studio_L4"},
        },
    }
    return graph, width, height


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(comfy_port: int):
    comfy_base = f"http://127.0.0.1:{comfy_port}"

    def comfy_json(path: str, payload: dict | None = None, timeout: float = 12.0) -> dict:
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{comfy_base}{path}", data=data, headers=headers)
        with DIRECT_OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    class StudioHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def send_json(self, status: int, body: dict) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path

            if route in ("/", "/index.html"):
                html_bytes = (STATIC_DIR / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
                return

            if route == "/healthz":
                self.send_json(200, {"ok": True})
                return

            if route == "/api/status":
                try:
                    stats = comfy_json("/system_stats", timeout=4.0)
                    devices = stats.get("devices") or []
                    gpu_name = devices[0].get("name", "GPU") if devices else "Connected"
                    gpu_name = gpu_name.split(":")[0].replace("cuda", "").strip() or "NVIDIA L4"
                    ckpts = []
                    try:
                        obj = comfy_json("/object_info/CheckpointLoaderSimple", timeout=5.0)
                        raw_list = (
                            obj.get("CheckpointLoaderSimple", {})
                            .get("input", {})
                            .get("required", {})
                            .get("ckpt_name", [[]])[0]
                        )
                        if isinstance(raw_list, list):
                            ckpts = [str(x) for x in raw_list]
                    except Exception:
                        ckpts = []
                    if not ckpts:
                        ckpts = ["animagine-xl-4.0-opt.safetensors", "v1-5-pruned-emaonly-fp16.safetensors"]
                    ckpts.sort(key=lambda c: (0 if "animagine" in c.lower() else 1, c))
                    self.send_json(
                        200,
                        {
                            "ok": True,
                            "online": True,
                            "gpu": gpu_name,
                            "checkpoints": ckpts,
                            "comfy_url": comfy_base,
                            "comfy_port": comfy_port,
                        },
                    )
                except Exception:
                    self.send_json(
                        200,
                        {
                            "ok": True,
                            "online": False,
                            "gpu": "",
                            "checkpoints": ["animagine-xl-4.0-opt.safetensors", "v1-5-pruned-emaonly-fp16.safetensors"],
                            "comfy_url": comfy_base,
                            "comfy_port": comfy_port,
                        },
                    )
                return

            if route.startswith("/api/job/"):
                prompt_id = urllib.parse.unquote(route[len("/api/job/") :]).strip("/")
                if not prompt_id:
                    self.send_json(400, {"ok": False, "error": "Missing prompt_id"})
                    return
                try:
                    hist = comfy_json(f"/history/{urllib.parse.quote(prompt_id)}", timeout=8.0)
                    entry = hist.get(prompt_id)
                    if not entry:
                        self.send_json(200, {"ok": True, "state": "running"})
                        return
                    status_info = entry.get("status") or {}
                    if status_info.get("status_str") == "error":
                        self.send_json(200, {"ok": True, "state": "error", "error": "云端采样执行报错，请检查提示词或模型"})
                        return
                    outputs = entry.get("outputs") or {}
                    for node_out in outputs.values():
                        imgs = node_out.get("images") or []
                        if imgs:
                            img = imgs[0]
                            q = urllib.parse.urlencode(
                                {
                                    "filename": img.get("filename", ""),
                                    "subfolder": img.get("subfolder", ""),
                                    "type": img.get("type", "output"),
                                }
                            )
                            self.send_json(
                                200,
                                {
                                    "ok": True,
                                    "state": "done",
                                    "filename": img.get("filename", "output.png"),
                                    "image_url": f"/api/image?{q}",
                                    "download_url": f"/api/image?{q}&download=1",
                                },
                            )
                            return
                    self.send_json(200, {"ok": True, "state": "running"})
                except Exception as exc:
                    self.send_json(502, {"ok": False, "error": f"查询任务状态失败: {exc}"})
                return

            if route == "/api/image":
                qs = urllib.parse.parse_qs(parsed.query)
                filename = (qs.get("filename") or [""])[0]
                subfolder = (qs.get("subfolder") or [""])[0]
                img_type = (qs.get("type") or ["output"])[0]
                is_download = (qs.get("download") or ["0"])[0] == "1"
                if not filename:
                    self.send_json(400, {"ok": False, "error": "Missing filename"})
                    return
                upstream_qs = urllib.parse.urlencode(
                    {"filename": filename, "subfolder": subfolder, "type": img_type}
                )
                try:
                    with DIRECT_OPENER.open(f"{comfy_base}/view?{upstream_qs}", timeout=20.0) as resp:
                        img_bytes = resp.read()
                        ctype = resp.headers.get("Content-Type", "image/png")
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(img_bytes)))
                    if is_download:
                        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                        dl_name = f"L4_{stamp}_{pathlib.Path(filename).name}"
                        self.send_header("Content-Disposition", f'attachment; filename="{dl_name}"')
                    else:
                        self.send_header("Cache-Control", "private, max-age=3600")
                    self.end_headers()
                    self.wfile.write(img_bytes)
                except Exception as exc:
                    self.send_json(502, {"ok": False, "error": f"读取图像失败（云端实例可能已缩零清空内存）: {exc}"})
                return

            self.send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path != "/api/generate":
                self.send_json(404, {"ok": False, "error": "Not found"})
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            except Exception:
                self.send_json(400, {"ok": False, "error": "请求格式错误"})
                return

            prompt_text = str(payload.get("prompt") or "").strip()
            if not prompt_text:
                self.send_json(400, {"ok": False, "error": "请输入画面描述"})
                return
            if len(prompt_text) > 2000:
                self.send_json(400, {"ok": False, "error": "提示词过长（上限 2000 字符）"})
                return

            hit = FORBIDDEN_RE.search(prompt_text)
            if hit:
                self.send_json(
                    400,
                    {
                        "ok": False,
                        "error": f"已本地拦截敏感词「{hit.group(0)}」（未发送至云端），请保持合规描述以保护主账号安全",
                    },
                )
                return

            ratio = str(payload.get("ratio") or "2:3")
            if ratio not in ("2:3", "1:1", "3:2"):
                ratio = "2:3"
            checkpoint = str(payload.get("model") or "animagine-xl-4.0-opt.safetensors")
            client_id = str(payload.get("client_id") or "")
            seed = random.randint(1, 2_147_483_647)

            graph, width, height = build_prompt_graph(prompt_text, ratio, checkpoint, seed)
            req_body = {"prompt": graph}
            if client_id:
                req_body["client_id"] = client_id

            try:
                res = comfy_json("/prompt", payload=req_body, timeout=15.0)
                prompt_id = res.get("prompt_id")
                if not prompt_id:
                    self.send_json(502, {"ok": False, "error": f"云端未返回任务 ID: {res}"})
                    return
                self.send_json(
                    200,
                    {
                        "ok": True,
                        "prompt_id": prompt_id,
                        "width": width,
                        "height": height,
                        "seed": seed,
                    },
                )
            except urllib.error.URLError:
                self.send_json(
                    503,
                    {"ok": False, "error": "本地代理尚未连通云端 L4，请等待唤醒完成或运行 start-comfyui.sh"},
                )
            except Exception as exc:
                self.send_json(502, {"ok": False, "error": f"提交生图请求失败: {exc}"})

    return StudioHandler


def main() -> int:
    ap = argparse.ArgumentParser(description="Minimalist + Flowchart Dual-Mode Studio Server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8180)
    ap.add_argument("--comfy-port", type=int, default=8188)
    ns = ap.parse_args()

    srv = ThreadingHTTPServer((ns.host, ns.port), make_handler(ns.comfy_port))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
