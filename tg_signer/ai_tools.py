import base64
import json
import os
import pathlib
from typing import TYPE_CHECKING, Union

import json_repair
from typing_extensions import Optional, Required, TypedDict

if TYPE_CHECKING:
    from openai import AsyncOpenAI  # 在性能弱的机器上导入openai包实在有些慢

from tg_signer.utils import UserInput, atomic_write_json, print_to_user

DEFAULT_MODEL = "gpt-4o"

DEFAULT_CHOOSE_OPTION_BY_IMAGE_PROMPT = """你是一个**图片识别助手**，可以根据提供的图片和问题选择出**唯一正确**的选项，如果你觉得每个都不对，也要给出一个你认为最符合的答案，以如下JSON格式输出你的回复：
{
  "option": 1,  // 整数，表示选项的序号，从0开始。
  "reason": "这么选择的原因，30字以内"
}
option字段表示你选择的选项。
"""

DEFAULT_CHOOSE_OPTIONS_BY_IMAGE_PROMPT = (
    "You solve Telegram bot visual or text verification challenges. "
    "Use the image, caption, and button options to decide which button(s) "
    "must be clicked, in exact order. Challenges may ask to complete a poem, "
    "idiom, phrase, math result, or image question. The buttons may come from "
    "an inline keyboard or a reply keyboard. Return JSON only: "
    '{"options":[1],"reason":"short reason"}. '
    "The options field must be a list of option indexes starting at 1. "
    "If only one click is needed, return a one-item list."
)

DEFAULT_EXTRACT_TEXT_BY_IMAGE_PROMPT = (
    "You are an OCR assistant. Extract the most relevant text from the image. "
    "Return plain text only, no markdown, no explanation."
)

DEFAULT_CALCULATE_PROBLEM_PROMPT = (
    "你是一个**答题助手**，可以根据用户的问题给出正确的回答，只需要回复答案，不要解释，不要输出任何其他内容。"
)


def encode_image(image: bytes):
    return base64.b64encode(image).decode("utf-8")


class OpenAIConfig(TypedDict, total=False):
    api_key: Required[str]
    base_url: Optional[str]
    model: Optional[str]


class OpenAIConfigManager:
    def __init__(self, workdir: Union[str, pathlib.Path]):
        self.workdir = pathlib.Path(workdir)

    def get_config_file(self) -> pathlib.Path:
        return self.workdir / ".openai_config.json"

    def has_env_config(self):
        return bool(os.environ.get("OPENAI_API_KEY"))

    def has_config(self) -> bool:
        return bool(self.load_config())

    def load_file_config(self) -> Optional[dict]:
        config_file = self.get_config_file()
        if config_file.exists():
            with open(config_file, "r", encoding="utf-8") as fp:
                c = json.load(fp)
            if isinstance(c, dict) and "api_key" in c:
                raw_key = c.get("api_key")
                if isinstance(raw_key, str) and raw_key.startswith("enc:v1:"):
                    try:
                        from backend.utils.secret_box import decrypt_secret

                        decrypted = decrypt_secret(raw_key)
                        c["api_key"] = decrypted or ""
                    except Exception:
                        c["api_key"] = ""
                if c.get("api_key"):
                    return c
        return None

    def save_config(self, api_key: str, base_url: str = None, model: str = None):
        config_file = self.get_config_file()
        config = OpenAIConfig(api_key=api_key, base_url=base_url, model=model)
        atomic_write_json(config_file, config, indent=2)

    def load_config(self) -> Optional[OpenAIConfig]:
        # 环境变量优先
        if self.has_env_config():
            return OpenAIConfig(
                api_key=os.environ["OPENAI_API_KEY"],
                base_url=os.environ.get("OPENAI_BASE_URL"),
                model=os.environ.get("OPENAI_MODEL", DEFAULT_MODEL),
            )
        return self.load_file_config()

    def ask_for_config(self):
        print_to_user("开始配置OpenAI API并保存至本地。")
        input_ = UserInput()
        api_key = input_("请输入 OPENAI_API_KEY: ").strip()
        while not api_key:
            print_to_user("API Key不能为空！")
            api_key = input_("请输入 OPENAI_API_KEY: ").strip()

        base_url = (
            input_(
                "请输入 OPENAI_BASE_URL (可选，直接回车使用默认OpenAI地址): "
            ).strip()
            or None
        )
        model = (
            input_(
                f"请输入 OPENAI_MODEL (可选，直接回车使用默认模型({DEFAULT_MODEL})): "
            ).strip()
            or None
        )
        self.save_config(api_key, base_url=base_url, model=model)
        print_to_user("OpenAI配置已保存。")
        return self.load_config()


class _HttpxChatCompletions:
    def __init__(self, api_key: str, base_url: Optional[str], timeout: float = 45.0):
        self._api_key = str(api_key or "").strip()
        raw_base = str(base_url or "https://api.openai.com/v1").strip().rstrip("/")
        if not raw_base:
            raw_base = "https://api.openai.com/v1"
        self._endpoint = (
            raw_base
            if raw_base.endswith("/chat/completions")
            else f"{raw_base}/chat/completions"
        )
        self._timeout = float(timeout or 45.0)

    async def create(
        self,
        *,
        model: str,
        messages: list,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        response_format: Optional[dict] = None,
        stream: bool = False,
        **extra,
    ):
        from types import SimpleNamespace
        import httpx

        payload: dict = {
            "model": model,
            "messages": messages,
            "stream": bool(stream),
        }
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
        if temperature is not None:
            payload["temperature"] = float(temperature)
        if response_format is not None:
            payload["response_format"] = response_format
        for k, v in extra.items():
            if v is not None:
                payload[k] = v

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        async with httpx.AsyncClient(timeout=self._timeout) as http_client:
            resp = await http_client.post(self._endpoint, json=payload, headers=headers)
            if resp.status_code >= 400:
                detail = resp.text[:300]
                try:
                    err_json = resp.json()
                    if isinstance(err_json, dict):
                        err_obj = err_json.get("error")
                        if isinstance(err_obj, dict) and err_obj.get("message"):
                            detail = str(err_obj["message"])
                        elif err_json.get("detail"):
                            detail = str(err_json["detail"])
                except Exception:
                    pass
                raise RuntimeError(f"HTTP {resp.status_code}: {detail}")
            data = resp.json()

        choices_raw = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices_raw, list) or not choices_raw:
            raise RuntimeError(f"AI 返回格式异常: {str(data)[:200]}")
        choices = []
        for ch in choices_raw:
            msg = (ch or {}).get("message") or {}
            content = msg.get("content")
            if isinstance(content, list):
                content = "".join(
                    str(part.get("text") or "")
                    for part in content
                    if isinstance(part, dict)
                )
            choices.append(
                SimpleNamespace(
                    message=SimpleNamespace(content=str(content or "")),
                )
            )
        return SimpleNamespace(choices=choices)


class _HttpxOpenAIClient:
    """Zero-dependency OpenAI-compatible client fallback powered by httpx."""

    def __init__(self, api_key: str, base_url: Optional[str] = None, timeout: float = 45.0):
        from types import SimpleNamespace

        self.chat = SimpleNamespace(
            completions=_HttpxChatCompletions(
                api_key=api_key,
                base_url=base_url,
                timeout=timeout,
            )
        )

    async def close(self) -> None:
        return None


def get_openai_client(
    api_key: str = None,
    base_url: str = None,
    **kwargs,
) -> Optional["AsyncOpenAI"]:
    clean_key = str(api_key or "").strip()
    if not clean_key:
        return None
    try:
        from openai import AsyncOpenAI, OpenAIError

        try:
            return AsyncOpenAI(api_key=clean_key, base_url=base_url, **kwargs)
        except OpenAIError:
            return None
    except ImportError:
        timeout = float(kwargs.get("timeout", 45.0) or 45.0)
        return _HttpxOpenAIClient(api_key=clean_key, base_url=base_url, timeout=timeout)  # type: ignore[return-value]


class AITools:
    def __init__(self, cfg: OpenAIConfig):
        self.client = get_openai_client(
            api_key=cfg["api_key"], base_url=cfg.get("base_url")
        )
        self.default_model = cfg.get("model") or DEFAULT_MODEL

    async def choose_option_by_image(
        self,
        image: bytes,
        query: str,
        options: list[tuple[int, str]],
        client: "AsyncOpenAI" = None,
        model: str = None,
        system_prompt: str | None = None,
        temperature=0.1,
    ) -> int:
        sys_prompt = (system_prompt or "").strip() or DEFAULT_CHOOSE_OPTION_BY_IMAGE_PROMPT
        client = client or self.client
        if client is None:
            raise RuntimeError("OpenAI client is not configured")
        model = model or self.default_model
        text_query = f"问题为：{query}, 选项为：{json.dumps(options)}。"
        messages = [
            {"role": "system", "content": sys_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": text_query},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{encode_image(image)}"
                        },
                    },
                ],
            },
        ]
        # noinspection PyTypeChecker
        completion = await client.chat.completions.create(
            messages=messages,
            model=model,
            response_format={"type": "json_object"},
            stream=False,
            temperature=temperature,
        )
        message = completion.choices[0].message
        result = json_repair.loads(message.content or "")
        if not isinstance(result, dict) or "option" not in result:
            raise ValueError(f"Unexpected LLM JSON output: {result!r}")
        return int(result["option"])

    async def choose_options_by_image(
        self,
        image: bytes,
        query: str,
        options: list[tuple[int, str]],
        client: "AsyncOpenAI" = None,
        model: str = None,
        system_prompt: str | None = None,
        temperature=0.1,
    ) -> list[int]:
        sys_prompt = (system_prompt or "").strip() or DEFAULT_CHOOSE_OPTIONS_BY_IMAGE_PROMPT
        client = client or self.client
        if client is None:
            raise RuntimeError("OpenAI client is not configured")
        model = model or self.default_model
        text_query = (
            f"Question/caption:\n{query}\n\n"
            f"Button options in row order:\n{json.dumps(options, ensure_ascii=False)}"
        )
        messages = [
            {"role": "system", "content": sys_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": text_query},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{encode_image(image)}"
                        },
                    },
                ],
            },
        ]
        completion = await client.chat.completions.create(
            messages=messages,
            model=model,
            response_format={"type": "json_object"},
            stream=False,
            temperature=temperature,
        )
        result = json_repair.loads(completion.choices[0].message.content or "")
        if not isinstance(result, dict):
            return []
        raw_options = result.get("options")
        if raw_options is None:
            raw_options = [result.get("option")]
        if not isinstance(raw_options, list):
            raw_options = [raw_options]
        selected: list[int] = []
        for item in raw_options:
            try:
                selected.append(int(item))
            except (TypeError, ValueError):
                continue
        return selected

    async def extract_text_by_image(
        self,
        image: bytes,
        query: str = "",
        client: "AsyncOpenAI" = None,
        model: str = None,
        system_prompt: str | None = None,
        temperature=0.1,
    ) -> str:
        sys_prompt = (system_prompt or "").strip() or DEFAULT_EXTRACT_TEXT_BY_IMAGE_PROMPT
        client = client or self.client
        if client is None:
            raise RuntimeError("OpenAI client is not configured")
        model = model or self.default_model
        text_query = query or "Extract the key text from this image."
        messages = [
            {"role": "system", "content": sys_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": text_query},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{encode_image(image)}"
                        },
                    },
                ],
            },
        ]
        completion = await client.chat.completions.create(
            messages=messages,
            model=model,
            stream=False,
            temperature=temperature,
        )
        return (completion.choices[0].message.content or "").strip()

    async def calculate_problem(
        self,
        query: str,
        client: "AsyncOpenAI" = None,
        model: str = None,
        system_prompt: str | None = None,
        temperature=0.1,
    ) -> str:
        sys_prompt = (system_prompt or "").strip() or DEFAULT_CALCULATE_PROBLEM_PROMPT
        model = model or self.default_model
        client = client or self.client
        if client is None:
            raise RuntimeError("OpenAI client is not configured")
        text = f"问题是: {query}\n\n只需要给出答案，不要解释，不要输出任何其他内容。The answer is:"
        # noinspection PyTypeChecker
        completion = await client.chat.completions.create(
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": text},
            ],
            model=model,
            stream=False,
            temperature=temperature,
        )
        return (completion.choices[0].message.content or "").strip()

    async def get_reply(
        self,
        prompt: str,
        query: str,
        client: "AsyncOpenAI" = None,
        model: str = None,
    ) -> str:
        model = model or self.default_model
        client = client or self.client
        if client is None:
            raise RuntimeError("OpenAI client is not configured")
        messages = [
            {
                "role": "system",
                "content": prompt,
            },
            {"role": "user", "content": f"{query}"},
        ]
        # noinspection PyTypeChecker
        completion = await client.chat.completions.create(
            messages=messages,
            model=model,
            stream=False,
        )
        message = completion.choices[0].message
        return message.content
