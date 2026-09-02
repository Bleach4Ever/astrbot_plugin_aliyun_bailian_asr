"""阿里云百炼 ASR 提供商渠道的共享常量。

独立成模块以避免 main.py 顶层导入适配器模块时提前触发
register_provider_adapter 注册（该注册应在 initialize() 中统一完成）。
"""

# Provider 类型名（同时作为提供商配置中的 type 字段）
BAILIAN_ASR_PROVIDER_TYPE = "dashscope_bailian_asr"
# WebUI 配置模板显示名
BAILIAN_ASR_TEMPLATE_NAME = "阿里云百炼 ASR (语音转文字)"
# 默认模型：支持同步调用、本地文件上传、最长 5 分钟音频
DEFAULT_BAILIAN_ASR_MODEL = "qwen3-asr-flash"
# 默认地域（华北2-北京）的 API 基础地址模板，可被 api_base 覆盖
DEFAULT_BAILIAN_ASR_API_BASE = (
    "https://{workspace_id}.cn-beijing.maas.aliyuncs.com/api/v1"
)

# 阿里云百炼 ASR 提供商的新增配置模板（WebUI 添加提供商时使用）
BAILIAN_ASR_DEFAULT_CONFIG = {
    "id": "dashscope_bailian_asr_default",
    "provider": "aliyun",
    "type": BAILIAN_ASR_PROVIDER_TYPE,
    "provider_type": "speech_to_text",
    "enable": False,
    "api_key": "",
    "workspace_id": "",
    "api_base": "",
    "model": DEFAULT_BAILIAN_ASR_MODEL,
    "language": "",
    "enable_itn": True,
    "timeout": 120,
}

# 插件 Web API 路由（register_web_api 使用，含前导斜杠）
BAILIAN_ASR_ROUTE_TRANSCRIBE = "/astrbot_plugin_aliyun_bailian_asr/asr/transcribe"
BAILIAN_ASR_ROUTE_STATUS = "/astrbot_plugin_aliyun_bailian_asr/asr/status"

# Web Chat 前端调用插件扩展接口使用的路径（pluginExtensionPath 格式，无前导斜杠）。
# 将该值填入核心配置 webchat_asr_settings.endpoint 即可在 Web Chat 输入框启用独立按钮。
BAILIAN_ASR_WEBCHAT_ENDPOINT = "astrbot_plugin_aliyun_bailian_asr/asr/transcribe"
