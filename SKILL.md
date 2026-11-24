---
name: elidli-gcp-credit-gpu-deploy
description: >-
  专用于帮助 Gemini（Google AI Pro / Ultra）订阅用户领取月度 Cloud 赠金，并在 Cloud Run NVIDIA L4（24GB）上
  快速部署和使用纯内存无痕缩零版 ComfyUI 合规生图环境。凡用户询问用 Google/Gemini 订阅福利部署生图模型、
  启动/关闭云端生图环境或更换生图模型时启用；每次启用本技能必须最先向用户明确告知三大风险。
---

# Gemini 订阅福利快速部署生图模型 (`elidli-gcp-credit-gpu-deploy`)

只做一件事：帮 **Gemini（Google AI Pro \$10/月 · Ultra 5x \$40/月 · Ultra 20x \$100/月）** 订阅用户领出自带的 Google Cloud 月度赠金，快速部署并使用**按秒计费、空闲归零、无云存储桶留痕、仅本机 `127.0.0.1:8188` 访问**的 **Cloud Run L4（24GB）ComfyUI 合规生图服务**。

---

## 0. 硬性前置门禁：每次启用必先告知三大风险（禁止跳过）

**无论首次部署、更换生图模型还是日常唤醒启动，触发本技能后的第一轮回复必须先向用户完整说明以下 3 条风险；首次建云资源前须获用户明确同意：**

1. **主账号连坐封号风险（内容红线）**：云端实例直接绑定你的 Gemini 付费订阅主账号。**严禁生成色情露骨（NSFW）或任何性感擦边图**（尤其是二次元大眼画风叠加泳装/暴露极易被欧美算法“未成年误判”，触发 Google 最高级封号，连带封停 Gmail、Google Drive、Gemini 订阅与 Antigravity 且极难申诉）。ComfyUI 会将提示词写入图片元数据，**负向词也严禁出现 `loli` 等高敏直球词**（统一使用正向 `adult woman / adult man` + `rating: general, safe`，负向 `child, kid, underage, nsfw, explicit, nude, revealing clothes`）。凡涉边界内容必须物理隔离到本机 `--offline` 离线运行。
2. **计费与忘关网页暗烧风险（费用红线）**：新加坡节点 `4 vCPU + 16 GiB + 1×L4(24GB)` 开机活跃期约 **\$1.19 / 小时**，镜像仓库静态存放约 **\$1.25 / 月**（均优先抵扣订阅赠金；若赠金耗尽或未领到账，会直接扣结算账号绑定的信用卡）。虽已内置 30 分钟无新出图自动断连守卫，但用完仍建议主动执行 `stop` 断开以立即归零停费。
3. **无云盘纯内存防丢提醒（数据红线）**：为做到 **\$0 云存储桶费用**且不在 Google 云盘留下任何图片与提示词记录，默认**不挂载任何 Cloud Storage 存储桶**；生成的图片仅存在于容器临时内存 `/tmp/comfy/output`，实例缩容关闭即永久销毁——**满意的图片必须在网页上当场右键保存到本地电脑**。

---

## 1. 标准四步快速交付流程

### Step 1：领出订阅赠金 + 本机 GCP 体检
1. **领券核验**：引导或通过内置浏览器检查 `https://me.developers.google.com/benefits`（须为个人 `@gmail.com` 订阅主账号 + `Paid 1` 正式结算账号；勾选「始终使用此结算账号」让后续每月 \$10/\$40/\$100 自动入账；纯 Free Trial 试用期 GPU 配额为 `0`）。
2. **环境体检**（自动查项目、API 开启状态、区域与本机非标 OAuth `aud`）：
   ```bash
   python3 ~/.agents/skills/elidli-gcp-credit-gpu-deploy/scripts/gpu_ctl.py audit --region asia-southeast1
   ```
   - 亚太最近支持区固定用 **`asia-southeast1`（新加坡）**（东京不支持 Cloud Run L4）。
   - 若缺 `run / cloudbuild / artifactregistry / storage` API，向用户说明并获授权后启用（若同会话加载了 `gcloud` 技能，原生命令须先跑 `gcloud help <leaf_command>`）。

### Step 2：生成生图工程目录并打入合规生图模型
1. **一键生成独立目录**（切勿写入用户当前业务 Git 仓库）：
   ```bash
   python3 ~/.agents/skills/elidli-gcp-credit-gpu-deploy/scripts/gpu_ctl.py init --dir ~/Documents/comfyui-cloud-l4
   ```
2. **机房直拉权重打入同区 OCI 镜像层，打完即删临时桶**：
   - 先构建基础 ComfyUI CUDA 镜像；
   - 若模型体积大（如 `SD 1.5` + 合规人物/动漫模型 `Animagine XL 4.0`），临时创建私有中转桶并用 `gpu_ctl.py stage-model` 走 Cloud Build 10Gbps 网络拉取 HuggingFace 权重，通过二阶段 `Dockerfile.fast` 将 `.safetensors` 与预设工作流直接打入 `asia-southeast1` Artifact Registry 镜像层（0 `/tmp` 内存占用、秒级加载）；
   - **镜像推送成功后，立即删除临时中转存储桶**（`gcloud storage rm --recursive gs://<staging-bucket>/`），确保云端无存储桶残留与双份存储费。

### Step 3：纯内存无痕缩零部署 Cloud Run L4
- 固定省钱安全参数（详见 [architecture-and-pitfalls.md](./references/architecture-and-pitfalls.md)）：
  - `--region=asia-southeast1 --execution-environment=gen2`
  - `--gpu=1 --gpu-type=nvidia-l4 --no-gpu-zonal-redundancy --cpu=4 --memory=16Gi`（比 8vCPU/32GiB 省 30% 小时费）
  - `--min-instances=0 --max-instances=1 --no-cpu-throttling --timeout=600 --session-affinity --no-allow-unauthenticated`
  - 若 Step 1 `audit` 显示 `needs_custom_audience: true`，必须加上 `--add-custom-audiences=<jwt_aud>`（否则本地代理报 `401 invalid_token`）。
  - **不挂任何 `--add-volume` 云存储卷**，容器内固定 `--output-directory /tmp/comfy/output --user-directory /tmp/comfy/user --enable-cors-header "*" --disable-partner-nodes`。

### Step 4：启动带防空烧守卫的本地代理与极简/流程图双模式工作台并完成首图验收
```bash
python3 ~/.agents/skills/elidli-gcp-credit-gpu-deploy/scripts/gpu_ctl.py proxy start --service comfyui-l4 --port 8188 --studio-port 8180 --idle-min 30
python3 ~/.agents/skills/elidli-gcp-credit-gpu-deploy/scripts/gpu_ctl.py proxy status --port 8188 --studio-port 8180
python3 ~/.agents/skills/elidli-gcp-credit-gpu-deploy/scripts/gpu_ctl.py proxy stop --port 8188 --studio-port 8180
```
- **双模式自由切换入口**：
  - **默认推荐入口 `http://127.0.0.1:8180`（L4 Studio 双模式壳）**：默认打开**「输入框 + 选比例 + 下载按钮」极简模式**（自动注入合规正负向护栏词并本地前置拦截高危词），页面顶栏可一键无缝切换到 **「流程图」模式**（内嵌原生 ComfyUI，互不丢状态）。
  - **原生直连入口 `http://127.0.0.1:8188`**：在流程图模式下按快捷键 **`W`** 可展开左侧「工作流」抽屉。
- **必做三项验收**：① 裸请求公网 `.run.app` 返回 `403`；② `127.0.0.1:8188/system_stats` 识别 `NVIDIA L4`；③ 在 `127.0.0.1:8180` 实测极简模式出图、下载与「极简/流程图」切换无误，提醒用户满意作品及时点击下载存回本地电脑。
