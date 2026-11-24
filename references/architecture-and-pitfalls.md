# 架构细节、踩坑根因与计费速算参考

## 1. 七大必防工程与风控陷阱

### 1.1 默认优先「无云存储桶 · 纯内存无痕模式」（零存储桶费 + 零云盘留痕）
- **对比结论**：
  - **纯内存无痕模式（默认推荐）**：不挂载任何 Cloud Storage 桶，将 `--output-directory` 与 `--user-directory` 指向容器临时目录 `/tmp/comfy/{output,user}`，启动时自动从镜像 `/opt/preset_workflows/` 拷入预设工作流。用户在网页画完直接右键保存到本地电脑；一旦停止代理容器缩零，云端内存自动彻底销毁——**无任何 GCS 存储费、无 GCSFuse 挂载开销、更不会在 Google 云盘留下历史图片与提示词元数据**。
  - **清理构建期中转桶**：使用二阶段构建把大模型打入 Artifact Registry 镜像层后，原 GCS 中转桶内的模型副本即成冗余（8.5 GB 约 \$0.17/月），经用户确认后直接删除中转桶，只保留单份镜像层。
  - **GCS 挂载模式（仅按需可选）**：仅当用户明确要求跨关机永久保留云端历史图片，或需要频繁通过 `add-lora` 热上传外部 LoRA 且不愿重打镜像时才启用。

### 1.2 二次元“年龄误判”封号雷区与 PNG 元数据高敏词避坑
- **二次元擦边误判风险**：欧美云平台自动安全分类器很难区分二次元大眼少女画风的真实年龄设定；一旦用绑定 Google AI 订阅的主账号跑泳装/内衣/性感擦边，极易被误判为未成年不良内容并触发 **Google 主账号全局封禁（连坐 Gmail、Google Drive、Google AI Pro/Ultra 订阅与 Antigravity）**。此类需求必须严格物理隔离至本机离线环境。
- **禁止在负向词中写 `loli` 等高敏词**：ComfyUI 默认将完整正负向提示词 JSON 嵌入输出 `.png` 的 Metadata。切勿在 Negative 框里写 `loli` 等直球敏感词，应改用：
  - **正向锚定成年特征**：`adult woman, mature female, tall`（男角 `adult man, mature male, tall`）+ `rating: general, safe`
  - **负向使用标准排除词**：`child, kid, underage, childish, babyface, nsfw, explicit, nude, naked, revealing clothes, cleavage, underwear, swimsuit`

### 1.3 非默认 OAuth 客户端导致 `401 invalid_token`
- **现象**：服务开启 `--no-allow-unauthenticated` 后，`gcloud run services proxy` 返回 `HTTP 401: The access token could not be verified`。
- **根因**：本机 `gcloud` 若通过非标准客户端登录，签发的 ID Token `aud` 不在 Cloud Run 默认受众列表内。
- **解法**：运行 `gpu_ctl.py audit` 自动提取 `jwt_aud`，在 `gcloud run deploy / services update` 中传入 `--add-custom-audiences=<jwt_aud>`（IAM 仍严格校验调用者身份权限，安全性不变）。

### 1.4 GCSFuse `mmap` 随机小块慢读 vs `/tmp` 内存溢出
- **根因**：`safetensors.safe_open()` 默认使用 `mmap` 按张量发起上千次小范围读取，直读 GCSFuse 挂载盘加载 6.5 GB 模型需 5～10 分钟；而启动前把全部 `.safetensors` 拷进 `/tmp`（即容器内存 `tmpfs`）会吃掉 8.5GB+ 内存并在多模型时直接触发超时或 OOM。
- **解法**：将固定主力大模型打入同区 **Artifact Registry OCI 镜像层**，Cloud Run `gen2` 按需块流式挂载镜像层，0 额外内存占用、`4 vCPU + 16 GiB` 即可秒级加载运行（比 `8 vCPU + 32 GiB` 省 30% 小时费）。

### 1.5 WebSocket 保活阻止缩容归零（过夜暗烧赠金）
- **根因**：只要浏览器开着 ComfyUI 标签页，前端 `/ws` WebSocket 就会重连保活，使实例持续按秒计费（约 \$1.19/小时）。
- **解法**：① 服务端设 `--timeout=600`（且不开启 `--use-http2` 以兼容 WebSocket Upgrade）；② 本地通过 `gpu_ctl.py proxy start --idle-min 30` 启动看门狗，连续 30 分钟无新推理自动关闭本地代理，强制云端在 1～2 分钟内缩容为 `0` 并清空临时内存。

### 1.6 本机系统代理劫持与跨域 `403`
- **解法**：本地命令统一注入 `NO_PROXY=127.0.0.1,localhost` 防止 Clash 劫持；容器内 ComfyUI 启动参数加入 `--enable-cors-header "*"` 与 `--disable-partner-nodes`。

### 1.7 ComfyUI `1.59+` 新版工作流显示入口
- 新版前端首次打开默认停在 `*Unsaved Workflow`（内置 `z_image_turbo` 演示页并提示缺模型，直接叉掉弹窗即可，本机无需下载任何模型），左侧栏默认收起。
- 预置工作流位于 `<user-directory>/default/workflows/<name>.json`，提醒用户在页面按键盘快捷键 **`W`**（或点最左侧从上往下第 4 个分支图标「工作流」）即可打开选用。

---

## 2. Cloud Run L4 支持区域与单价参考

- **官方支持 `nvidia-l4` 的主要区域**：
  - 亚太首选：`asia-southeast1`（新加坡，Tier 2 定价）
  - 美洲/欧洲：`us-central1`、`us-east4`、`europe-west1`、`europe-west4`
  - **不支持**：`asia-northeast1`（东京）
- **单价速算（`asia-southeast1`，无存储桶纯内存模式，`--no-gpu-zonal-redundancy`）**：
  - `1 × NVIDIA L4 (24GB)`：`\$0.0001867 / 秒` ≈ **\$0.672 / 小时**
  - `4 vCPU + 16 GiB RAM`：合计约 **\$0.52 / 小时**
  - **活跃整机合计**：**约 \$1.19 / 小时**（缩零时为 **\$0.00**）
  - **静态存放成本**：无 GCS 存储桶（**\$0.00**）；仅 Artifact Registry 镜像层（前 0.5 GB 免费，超出 `\$0.10 / GB / 月`，约 **\$1.25 / 月**），全部从订阅月度赠金自动抵扣。
