# astrbot_plugin_aliyun_bailian_asr

为 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 添加「阿里云百炼 ASR」模型提供商渠道（**语音转文字 / STT**）。

该插件将阿里云百炼（DashScope）的语音识别（ASR）能力接入 AstrBot 的语音转文字（STT）提供商体系。安装并配置后，AstrBot 便可以使用阿里云百炼将语音消息（如 QQ / Telegram 语音）转写为文字。

## 功能特性

- 在 WebUI「服务提供商 → 添加 → 语音转文字」中新增「**阿里云百炼 ASR**」渠道模板。
- 支持两类百炼 ASR 模型，根据模型名自动选择调用方式：
  - **同步识别**：`qwen3-asr-flash`、`qwen-audio-3.0-asr-flash`、`fun-asr-flash` 等，适用于 5 分钟以内的音频，支持公网 URL 与本地文件（Base64）上传。
  - **异步文件转写**：`qwen-audio-3.0-asr-flash-filetrans`、`qwen3-asr-flash-filetrans` 等，适用于最长 12 小时音频，仅接受公网音频 URL。
- 无需安装额外依赖（复用 AstrBot 已有的 `aiohttp`）。

## 安装

将本插件目录放入 `AstrBot/data/plugins/` 下，然后在 AstrBot WebUI 的「插件管理」中启用，或直接重启 AstrBot 使其自动加载。

## 使用方法

1. 获取[阿里云百炼 API Key](https://help.aliyun.com/zh/model-studio/get-api-key)与[业务空间 ID（Workspace ID）](https://help.aliyun.com/zh/model-studio/obtain-the-app-id-and-workspace-id)。
2. 打开 AstrBot WebUI →「服务提供商」→「添加」→「语音转文字」→ 选择「**阿里云百炼 ASR**」。
3. 填写以下配置项：

| 配置项 | 说明 |
| --- | --- |
| `api_key` | 阿里云百炼 API Key（必填）。 |
| `workspace_id` | 业务空间 ID，用于拼接默认 API 地址（必填）。 |
| `api_base` | API 基础地址（可选）。留空时默认使用 `https://{workspace_id}.cn-beijing.maas.aliyuncs.com/api/v1`（华北2-北京）。其他地域请自行填写对应地址。 |
| `model` | 模型名，默认 `qwen3-asr-flash`。填写 `*-filetrans` 模型将走异步文件转写。 |
| `language` | 音频语种提示（可选），如 `zh`、`en`。留空则自动识别。 |
| `enable_itn` | 是否开启逆文本正则化（将数字、金额等转为文字），默认开启。 |
| `timeout` | 请求超时时间（秒），默认 `120`。 |

4. 保存后点击「测试」验证配置，即可在 WebUI 中将其设为默认语音转文字提供商，或在会话管理 / 规则中按会话指定。

## Web Chat 语音转文字（独立于原录音）

网页聊天（web chat）中原有「录音 → 作为音频文件发送给对话模型」的行为保持不变。本插件另提供一个**独立**的「语音转文字」按钮：录音停止后立即调用百炼 ASR 转写为文字并发送文字（也可仅填入输入框）。

### 启用步骤

1. 确保已按上文配置并启用「阿里云百炼 ASR」提供商。
2. 在 AstrBot 系统配置（`webchat_asr_settings`）中设置：
   - `endpoint`：填 `astrbot_plugin_aliyun_bailian_asr/asr/transcribe`（留空则关闭该功能）。
   - `auto_send`：识别后是否自动发送文字；`false` 时仅将文字填入输入框，由用户确认后发送（默认 `true`）。
3. 刷新 Web 聊天页面，输入框会出现一个独立的「语音转文字」按钮（图标 `mdi-text-recognition`），与原录音按钮并列。

### 使用

- 点击「语音转文字」按钮开始录音，再次点击停止。
- 停止后自动将录音上传至插件的 `/asr/transcribe` 接口，转写结果按 `auto_send` 设置自动发送或填入输入框。
- 原「录音」按钮（语音输入，发送音频文件）行为不受任何影响，二者互不冲突。

### 说明

- 转写使用本插件的「阿里云百炼 ASR」提供商实例，与 AstrBot 全局「语音识别（provider_stt_settings）」设置相互独立。
- 该功能依赖核心 AstrBot 支持 `webchat_asr_settings` 配置项（≥ v4.x）。

## 说明与限制

- **同步模型（默认）**：单次请求即可返回结果，但音频须在 5 分钟以内；本地文件以 Base64 上传，编码后体积须 ≤ 10MB。
- **异步 filetrans 模型**：仅接受**公网可访问**的音频 URL（不支持本地文件），任务提交后自动轮询，最长等待约 10 分钟。
- 若使用美国地域的模型，请在模型名后加 `-us` 后缀（如 `qwen3-asr-flash-us`），并相应配置该地域的 `api_base` 与 API Key。

## 开发

- 提供商适配器实现：`provider/dashscope_bailian_asr.py`
- 插件入口（注册适配器、注入配置模板、Web Chat ASR 接口）：`main.py`
- Web Chat 前端适配：`dashboard/src/components/chat/ChatInput.vue`、`Chat.vue`（独立按钮 + 录音转写）

## 未来规划（TODO）

- **流式实时 ASR**：说话过程中边录边流式出字（interim 结果），停止后发送最终文字。当前版本为「录音停止后转写」；流式需在 web chat 增加音频帧 WebSocket 通道并接入百炼实时语音识别（`qwen-audio-3.0-asr-flash-streaming`），留待后续实现。

## 参考文档

- 实时语音识别：https://help.aliyun.com/zh/model-studio/real-time-speech-recognition-user-guide
- 非实时语音识别：https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide
