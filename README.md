# elidli-gcp-credit-gpu-deploy

专为 **Gemini（Google AI Pro / Ultra）订阅用户** 打造的 Agent Skill：帮你将订阅自带的 Google Developer Program 月度 Cloud 赠金（\$10～\$100/月）领出，一键在 **Google Cloud Run `NVIDIA L4 (24GB)`** 上部署并使用**按秒计费、空闲缩零、纯内存无痕、支持「极简 / 流程图」自由切换**的私密 ComfyUI 合规生图环境。

---

## ⚠️ 必读三大风险门禁（技能每次启用强制前置告知）

1. **主账号连坐封号风险（内容红线）**
   云端实例直接绑定你的 Google AI 付费订阅主账号。**严禁生成任何色情露骨（NSFW）或二次元泳装/暴露/性感擦边内容**（欧美云端审核极易对二次元大眼画风产生“未成年误判”，触发 Gmail / Google Drive / Gemini 订阅主账号全局封禁且极难申诉）。ComfyUI 默认将提示词写入 PNG Metadata，**负向词中也严禁出现 `loli` 等高敏直球词**。本工具已在本地极简壳内置敏感词前置拦截（`HTTP 400` 本地拦截，不发往云端）并自动补全 `rating: general, safe` 合规词。
2. **按秒计费与忘关网页暗烧风险（费用红线）**
   `asia-southeast1`（新加坡）`4 vCPU + 16 GiB + 1 × NVIDIA L4 (24GB)` 活跃期约 **\$1.19 / 小时**，同区 Artifact Registry 镜像层静态存储约 **\$1.25 / 月**（均优先抵扣订阅赠金；若赠金耗尽或未到账将扣绑定的银行卡）。本地代理已内置 **30 分钟无新出图自动断连守卫**，用完建议随手执行 `stop` 立即缩容归零（待机显卡 **\$0 / 小时**）。
3. **纯内存无存储桶防丢提醒（数据红线）**
   为实现 **\$0 Cloud Storage 存储桶费** 且不在云盘留下任何历史底稿与提示词记录，默认**不挂载任何云存储桶**，所有输出仅存于容器内存 `/tmp/comfy/output`，实例缩零关闭即永久销毁——**满意的图片请当场点击「下载 PNG」存回本机电脑**。

---

## 核心特性

- **双模式无损自由切换（`http://127.0.0.1:8180`）**
  - **极简模式（默认）**：只有「画面描述输入框 + `2:3 / 1:1 / 3:2` 比例切换 + 模型选择 + 下载按钮」，不碰复杂节点连线即可 13 秒级出高清大图。
  - **流程图模式**：点顶栏 **「流程图」** 零延迟切到原生 ComfyUI 节点画布（两边保活互不丢状态，也可直连 `127.0.0.1:8188`）。
- **告别 GCSFuse 慢读坑**：通过 Cloud Build 机房网络将 `.safetensors` 权重打入同区域 Artifact Registry OCI 镜像层，按需块流式加载，打完即删临时中转桶，单张 `Animagine XL 4.0`（28～32 步）实测约 **13.5 秒**。
- **全链路私密鉴权**：开启 `--no-allow-unauthenticated`，公网裸访问直接 `403`；自动检测非标 `gcloud` OAuth `jwt_aud` 解决 `401 invalid_token`，自动设置 `NO_PROXY` 避开本机系统代理回环。

---

## 安装方式（支持 Antigravity / Claude Code / Codex / Gemini CLI）

```bash
mkdir -p ~/.agents/skills
git clone https://github.com/litany-lty/elidli-gcp-credit-gpu-deploy.git \
  ~/.agents/skills/elidli-gcp-credit-gpu-deploy

# 按需软链到对应 Agent 的技能目录：
ln -s ~/.agents/skills/elidli-gcp-credit-gpu-deploy ~/.gemini/skills/elidli-gcp-credit-gpu-deploy
ln -s ~/.agents/skills/elidli-gcp-credit-gpu-deploy ~/.gemini/config/skills/elidli-gcp-credit-gpu-deploy
ln -s ~/.agents/skills/elidli-gcp-credit-gpu-deploy ~/.claude/skills/elidli-gcp-credit-gpu-deploy
```

安装后直接对 Agent 说：
> “用我的 Gemini 订阅赠金帮我部署云端 L4 生图环境”

Agent 会自动触发 `elidli-gcp-credit-gpu-deploy` 技能，先完成风险确认，再引导领券、体检环境、构建部署并拉起本地双模式工作台。

---

## 命令行工具速查

```bash
# 1. 环境与 OAuth 受众体检
python3 ~/.agents/skills/elidli-gcp-credit-gpu-deploy/scripts/gpu_ctl.py audit --region asia-southeast1

# 2. 初始化本地独立工程目录（含 Dockerfile、预设工作流、双模式极简壳与启动器）
python3 ~/.agents/skills/elidli-gcp-credit-gpu-deploy/scripts/gpu_ctl.py init --dir ~/Documents/comfyui-cloud-l4

# 3. 日常一键启动 / 查看状态 / 关停缩零
~/Documents/comfyui-cloud-l4/start-comfyui.sh               # 默认打开 127.0.0.1:8180 极简/流程图双模式壳
~/Documents/comfyui-cloud-l4/start-comfyui.sh start simple  # 指定进入极简模式
~/Documents/comfyui-cloud-l4/start-comfyui.sh start flow    # 指定进入流程图模式
~/Documents/comfyui-cloud-l4/start-comfyui.sh status
~/Documents/comfyui-cloud-l4/start-comfyui.sh stop
```

---

## 目录结构

```text
elidli-gcp-credit-gpu-deploy/
├── SKILL.md                                  # Agent 技能主规范（含前置风险门禁与标准四步流）
├── scripts/
│   └── gpu_ctl.py                            # GCP 体检、工程脚手架、机房拉取权重、代理与防空烧守卫
├── references/
│   └── architecture-and-pitfalls.md          # 七大工程与风控踩坑细节、区域与计费速算表
└── resources/
    └── comfyui/
        ├── Dockerfile.base                   # 无状态 PyTorch + ComfyUI 基础镜像
        ├── Dockerfile.fast                   # 二阶段模型权重与工作流 OCI 内嵌镜像
        ├── entrypoint.sh                     # /tmp 纯内存无痕启动入口
        ├── start-comfyui.sh                  # 本地一键代理 + 双模式壳 + 30 分钟空闲断连脚本
        ├── preset_workflows/                 # 预置合规 Animagine XL 4.0 与 SD 1.5 工作流
        └── studio/
            ├── server.py                     # 本地零依赖网关（含敏感词本地前置拦截与原图附件下载）
            └── index.html                    # 极简模式 / 流程图模式一键无损切换前端
```

## License

[MIT + NO CLAUDE License (MITNC-1.0)](./LICENSE)
