"""阿里云百炼（DashScope）语音转文字（ASR）模型提供商适配器。

将阿里云百炼的 ASR 能力接入 AstrBot 的语音转文字（STT）提供商体系，支持两类模型：

- 同步识别（qwen3-asr-flash / qwen-audio-3.0-asr-flash 等）：单次请求，适用于 5 分钟以内的音频，
  支持公网音频 URL 与本地文件（Base64 Data URL）上传。
- 异步文件转写（*-filetrans）：适用于最长 12 小时的音频，仅接受公网音频 URL，提交任务后轮询获取结果。

相关文档：
- 实时语音识别: https://help.aliyun.com/zh/model-studio/real-time-speech-recognition-user-guide
- 非实时语音识别: https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from urllib.parse import urlparse

import aiohttp

from astrbot.core.provider import STTProvider
from astrbot.core.provider.entities import ProviderType
from astrbot.core.provider.register import register_provider_adapter
from astrbot.core.utils.media_utils import MediaResolver

from .constants import (
    BAILIAN_ASR_PROVIDER_TYPE,
    DEFAULT_BAILIAN_ASR_API_BASE,
    DEFAULT_BAILIAN_ASR_MODEL,
)

# 异步转写轮询参数
_POLL_INTERVAL_SECONDS = 3
_POLL_MAX_WAIT_SECONDS = 600
_ASYNC_TASK_STATUS_SUCCEEDED = "SUCCEEDED"
_ASYNC_TASK_STATUS_FAILED = "FAILED"
_ASYNC_SUBTASK_STATUS_SUCCEEDED = "SUCCEEDED"
# 同步接口 Base64 上传的大小上限（字节）
_SYNC_BASE64_LIMIT_BYTES = 10 * 1024 * 1024


class BailianASRError(Exception):
    """阿里云百炼 ASR 调用错误。"""


def _is_public_url(url: str) -> bool:
    """判断是否为公网 http(s) 音频 URL。

    Args:
        url: 待判断的音频地址。

    Returns:
        True 表示是公网 http(s) URL。
    """
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _is_filetrans_model(model: str) -> bool:
    """判断模型是否为异步文件转写（filetrans）模型。

    Args:
        model: 模型名称。

    Returns:
        True 表示需要走异步文件转写接口。
    """
    return "filetrans" in (model or "").lower()


def _is_input_audio_style(model: str) -> bool:
    """判断模型是否使用 input_audio 请求格式。

    qwen-audio-3.0-asr-flash / fun-asr-flash 系列使用 input_audio 内容块，并需指定
    format / sample_rate；qwen3-asr-flash 等使用 audio 内容块与 asr_options 参数。

    Args:
        model: 模型名称。

    Returns:
        True 表示使用 input_audio 请求格式。
    """
    m = (model or "").lower()
    return "qwen-audio-3.0-asr-flash" in m or "fun-asr-flash" in m


def _extract_sync_text(data: dict) -> str:
    """从同步识别响应中提取识别文本，兼容多种返回结构。

    Args:
        data: 同步识别接口返回的 JSON 字典。

    Returns:
        识别出的文本，可能为空字符串。
    """
    output = data.get("output") or {}
    # qwen-audio-3.0-asr-flash 通过 multimodal-generation 端点的返回结构
    nested = output.get("output") or {}
    sentence = nested.get("sentence") or {}
    if isinstance(sentence, dict) and sentence.get("text"):
        return sentence["text"]
    if output.get("text"):
        return output["text"]
    if nested.get("text"):
        return nested["text"]
    # 标准 DashScope 多模态返回结构（qwen3-asr-flash）
    choices = output.get("choices") or []
    if choices:
        first = choices[0]
        if isinstance(first, dict):
            message = first.get("message") or {}
            content = message.get("content")
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("text"):
                        return part["text"]
            elif isinstance(content, str) and content.strip():
                return content
            if first.get("text"):
                return first["text"]
    return ""


def _extract_async_text(data: dict) -> str:
    """从异步转写结果 JSON 中提取识别文本。

    Args:
        data: 转写结果 JSON 字典。

    Returns:
        识别出的文本，可能为空字符串。
    """
    transcripts = data.get("transcripts") or []
    return "".join(
        transcript.get("text", "")
        for transcript in transcripts
        if transcript.get("text")
    )


@register_provider_adapter(
    BAILIAN_ASR_PROVIDER_TYPE,
    "阿里云百炼 ASR 语音转文字（STT）",
    provider_type=ProviderType.SPEECH_TO_TEXT,
    provider_display_name="阿里云百炼 ASR",
)
class ProviderDashScopeBailianASR(STTProvider):
    """阿里云百炼 ASR 语音转文字提供商。

    Args:
        provider_config: 提供商配置字典（api_key、workspace_id、model 等）。
        provider_settings: 提供商通用设置。
    """

    def __init__(self, provider_config: dict, provider_settings: dict) -> None:
        super().__init__(provider_config, provider_settings)
        self.api_key = str(provider_config.get("api_key", "") or "").strip()
        self.workspace_id = str(provider_config.get("workspace_id", "") or "").strip()
        raw_api_base = str(provider_config.get("api_base", "") or "").strip()
        if raw_api_base:
            self.api_base = raw_api_base.rstrip("/")
        else:
            self.api_base = DEFAULT_BAILIAN_ASR_API_BASE.format(
                workspace_id=self.workspace_id,
            )
        self.language = str(provider_config.get("language", "") or "").strip() or None
        self.enable_itn = bool(provider_config.get("enable_itn", True))
        self.timeout = int(provider_config.get("timeout", 120) or 120)
        self.set_model(
            str(
                provider_config.get("model", DEFAULT_BAILIAN_ASR_MODEL)
                or DEFAULT_BAILIAN_ASR_MODEL
            ).strip(),
        )
        self._session: aiohttp.ClientSession | None = None

    def _get_session(self) -> aiohttp.ClientSession:
        """获取可复用的 aiohttp 会话。"""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    def _headers(self, extra: dict | None = None) -> dict:
        """构造请求头。

        Args:
            extra: 需要附加的额外请求头。

        Returns:
            合并后的请求头字典。
        """
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if extra:
            headers.update(extra)
        return headers

    async def get_text(self, audio_url: str) -> str:
        """识别音频并返回文本。

        Args:
            audio_url: 音频 URL 或本地路径。

        Returns:
            识别出的文本。

        Raises:
            BailianASRError: 配置缺失或调用失败时抛出。
        """
        if not self.api_key:
            raise BailianASRError(
                "未配置阿里云百炼 API Key，请在提供商配置中填写 api_key。",
            )
        if not self.workspace_id and "{" not in self.api_base:
            raise BailianASRError(
                "未配置业务空间 ID（Workspace ID），请在提供商配置中填写 workspace_id。",
            )
        if _is_filetrans_model(self.model_name):
            return await self._transcribe_async(audio_url)
        return await self._recognize_sync(audio_url)

    async def _recognize_sync(self, audio_url: str) -> str:
        """使用同步多模态接口识别音频（适用于 5 分钟以内的音频）。

        Args:
            audio_url: 音频 URL 或本地路径。

        Returns:
            识别出的文本。

        Raises:
            BailianASRError: 请求失败或无法提取文本时抛出。
        """
        content = await self._build_audio_content(audio_url)
        parameters: dict = {}
        if _is_input_audio_style(self.model_name):
            # qwen-audio-3.0-asr-flash / fun-asr-flash 需要 format / sample_rate
            parameters.setdefault("format", "wav")
            parameters.setdefault("sample_rate", "16000")
            if self.language:
                parameters["language_hints"] = [self.language]
        else:
            asr_options: dict = {"enable_itn": self.enable_itn}
            if self.language:
                asr_options["language"] = self.language
            parameters["asr_options"] = asr_options

        payload = {
            "model": self.model_name,
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": content,
                    }
                ]
            },
            "parameters": parameters,
        }
        url = f"{self.api_base}/services/aigc/multimodal-generation/generation"
        data = await self._post_json(
            url,
            payload,
            extra_headers={"X-DashScope-SSE": "disable"},
        )
        text = _extract_sync_text(data)
        if not text:
            raise BailianASRError(
                "阿里云百炼 ASR 同步识别失败，未能从响应中提取到文本。"
                f"响应：{json.dumps(data, ensure_ascii=False)[:500]}",
            )
        return text

    async def _build_audio_content(self, audio_url: str) -> list[dict]:
        """构造音频输入内容块：公网 URL 直接透传，本地文件转为 Base64 Data URL。

        Args:
            audio_url: 音频 URL 或本地路径。

        Returns:
            供消息 content 使用的内容块列表。

        Raises:
            BailianASRError: 本地音频过大或处理失败时抛出。
        """
        if _is_public_url(audio_url):
            audio_ref = audio_url
        else:
            audio_ref = await self._encode_local_audio(audio_url)
        if _is_input_audio_style(self.model_name):
            return [
                {
                    "type": "input_audio",
                    "input_audio": {"data": audio_ref},
                }
            ]
        return [{"audio": audio_ref}]

    async def _encode_local_audio(self, audio_url: str) -> str:
        """将本地音频文件转换为 Base64 Data URL（MP3 源保留原格式以减小体积）。

        Args:
            audio_url: 本地音频路径。

        Returns:
            Base64 Data URL 字符串。

        Raises:
            BailianASRError: 文件过大或处理失败时抛出。
        """
        async with MediaResolver(
            audio_url,
            media_type="audio",
            default_suffix=".wav",
        ).as_path(preserve_mp3=True) as audio:
            data = audio.path.read_bytes()
            mime_type = audio.mime_type or "audio/wav"
        if len(data) > _SYNC_BASE64_LIMIT_BYTES:
            raise BailianASRError(
                "音频文件过大（Base64 编码后超过 10MB），阿里云百炼同步 ASR 仅支持较短音频；"
                "如需识别长音频，请使用 filetrans 异步转写模型并传入公网音频 URL。",
            )
        return f"data:{mime_type};base64,{base64.b64encode(data).decode('ascii')}"

    async def _transcribe_async(self, audio_url: str) -> str:
        """使用异步文件转写接口识别音频（适用于最长 12 小时音频，仅接受公网 URL）。

        Args:
            audio_url: 公网音频 URL。

        Returns:
            识别出的文本。

        Raises:
            BailianASRError: 输入非公网 URL 或任务失败时抛出。
        """
        if not _is_public_url(audio_url):
            raise BailianASRError(
                "异步转写（filetrans）模型仅接受公网音频 URL，无法识别本地文件。"
                "请传入可公网访问的音频链接，或改用同步模型（如 qwen3-asr-flash）。",
            )
        parameters: dict = {"channel_id": [0]}
        if self.language:
            parameters["language_hints"] = [self.language]
        payload = {
            "model": self.model_name,
            "input": {"file_urls": [audio_url]},
            "parameters": parameters,
        }
        url = f"{self.api_base}/services/audio/asr/transcription"
        data = await self._post_json(
            url,
            payload,
            extra_headers={"X-DashScope-Async": "enable"},
        )
        output = data.get("output") or {}
        task_id = output.get("task_id")
        if not task_id:
            raise BailianASRError(
                f"提交异步转写任务失败：{json.dumps(data, ensure_ascii=False)[:500]}",
            )

        transcription_url = await self._poll_task(task_id)
        result = await self._download_json(transcription_url)
        text = _extract_async_text(result)
        if not text:
            raise BailianASRError(
                "异步转写任务成功，但未能从结果中提取到文本。",
            )
        return text

    async def _poll_task(self, task_id: str) -> str:
        """轮询异步转写任务直至成功，返回转写结果下载地址。

        Args:
            task_id: 异步转写任务 ID。

        Returns:
            转写结果 JSON 的公网下载地址。

        Raises:
            BailianASRError: 任务失败或轮询超时时抛出。
        """
        url = f"{self.api_base}/tasks/{task_id}"
        deadline = time.monotonic() + _POLL_MAX_WAIT_SECONDS
        while time.monotonic() < deadline:
            data = await self._get_json(url)
            output = data.get("output") or {}
            status = output.get("task_status", "")
            if status == _ASYNC_TASK_STATUS_SUCCEEDED:
                results = output.get("results") or []
                for item in results:
                    if item.get(
                        "subtask_status"
                    ) == _ASYNC_SUBTASK_STATUS_SUCCEEDED and item.get(
                        "transcription_url"
                    ):
                        return item["transcription_url"]
                raise BailianASRError(
                    "异步转写任务成功，但未找到转写结果下载地址。",
                )
            if status in (_ASYNC_TASK_STATUS_FAILED, "CANCELED", "UNKNOWN"):
                message = output.get("message") or output.get("error") or ""
                raise BailianASRError(
                    f"异步转写任务失败：状态 {status}，信息：{message}",
                )
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)
        raise BailianASRError(
            f"异步转写任务轮询超时（{_POLL_MAX_WAIT_SECONDS}s），"
            "请稍后前往百炼控制台查看任务状态。",
        )

    async def _post_json(
        self,
        url: str,
        payload: dict,
        extra_headers: dict | None = None,
    ) -> dict:
        """发送 POST 请求并解析 JSON 响应。

        Args:
            url: 请求地址。
            payload: 请求体。
            extra_headers: 附加请求头。

        Returns:
            响应 JSON 字典。

        Raises:
            BailianASRError: 请求失败时抛出。
        """
        session = self._get_session()
        try:
            async with session.post(
                url,
                headers=self._headers(extra_headers),
                json=payload,
                timeout=aiohttp.ClientTimeout(total=self.timeout),
            ) as resp:
                text = await resp.text()
                return self._handle_response(resp.status, text)
        except aiohttp.ClientError as e:
            raise BailianASRError(f"阿里云百炼 ASR 网络请求失败：{e}") from e

    async def _get_json(self, url: str) -> dict:
        """发送 GET 请求并解析 JSON 响应。

        Args:
            url: 请求地址。

        Returns:
            响应 JSON 字典。

        Raises:
            BailianASRError: 请求失败时抛出。
        """
        session = self._get_session()
        try:
            async with session.get(
                url,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=self.timeout),
            ) as resp:
                text = await resp.text()
                return self._handle_response(resp.status, text)
        except aiohttp.ClientError as e:
            raise BailianASRError(f"阿里云百炼 ASR 网络请求失败：{e}") from e

    async def _download_json(self, url: str) -> dict:
        """下载并解析公网 JSON（转写结果文件）。

        Args:
            url: 转写结果下载地址。

        Returns:
            结果 JSON 字典。

        Raises:
            BailianASRError: 下载失败时抛出。
        """
        session = self._get_session()
        try:
            async with session.get(
                url,
                timeout=aiohttp.ClientTimeout(total=self.timeout),
            ) as resp:
                text = await resp.text()
                return self._handle_response(resp.status, text)
        except aiohttp.ClientError as e:
            raise BailianASRError(f"下载转写结果失败：{e}") from e

    def _handle_response(self, status: int, text: str) -> dict:
        """校验 HTTP 状态码并解析 JSON 响应。

        Args:
            status: HTTP 状态码。
            text: 响应体文本。

        Returns:
            解析后的 JSON 字典。

        Raises:
            BailianASRError: 状态码异常或响应非 JSON 时抛出。
        """
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise BailianASRError(
                f"阿里云百炼 ASR 返回了非 JSON 响应（HTTP {status}）：{text[:300]}",
            ) from e
        if status >= 400:
            message = (
                data.get("message")
                or data.get("error")
                or data.get("code")
                or text[:200]
            )
            raise BailianASRError(
                f"阿里云百炼 ASR 请求失败（HTTP {status}）：{message}",
            )
        return data

    async def terminate(self) -> None:
        """释放 aiohttp 会话等资源。"""
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None
