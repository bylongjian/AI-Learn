"""DeepSeek 模型适配层。

把 LangChain 的结构化输出封装成统一的 complete 方法，
并把上游异常翻译成“可重试 / 不可重试”两类，
让上层的重试策略不需要理解 OpenAI SDK 的错误细节。
"""

import json
import math

import httpx
from langchain_core.messages import BaseMessage
from langchain_deepseek import ChatDeepSeek
from openai import APIConnectionError, APIStatusError, ContentFilterFinishReasonError, LengthFinishReasonError
from pydantic import BaseModel
from app.core.config import Settings


# 标准 json 允许 NaN/Infinity，但 Pydantic 的有限浮点字段会拒绝；
# 这里提前在解析阶段就报错，避免把非法数字带进业务模型。
def _finite_json_number(value: str) -> float:
    """把 JSON 中的数字限制为有限值，拒绝 NaN/Infinity。"""

    number = float(value)
    if not math.isfinite(number):
        raise ValueError("AI JSON contains a non-finite number")
    return number


class ProviderFailure(Exception):
    """模型服务失败；retryable 决定上层是否值得重试。"""

    def __init__(self, retryable: bool, missing_config: bool = False):
        super().__init__("Upstream provider failed")
        self.retryable = retryable
        self.missing_config = missing_config


class DeepSeekProvider:
    """惰性创建模型客户端：没配 Key 时保持 llm=None，由调用方给出明确提示。"""

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None):
        self.llm = None
        # 外部传入 http_client 时由调用方负责关闭；只有自己创建的客户端才在 aclose 中释放。
        self._owns_async_client = http_client is None
        if settings.deepseek_api_key is not None and settings.deepseek_api_key.get_secret_value().strip():
            self.llm = ChatDeepSeek(
                model=settings.deepseek_model,
                api_key=settings.deepseek_api_key,
                api_base=settings.deepseek_base_url,
                temperature=0.5,
                max_tokens=5000,
                timeout=settings.generation_timeout_seconds,
                max_retries=0,
                # 关闭深度思考，换取更稳定的结构化 JSON 和更短的出题耗时。
                extra_body={"thinking": {"type": "disabled"}},
                http_async_client=http_client,
            )

    async def aclose(self) -> None:
        if self.llm is not None:
            try:
                self.llm.root_client.close()
            finally:
                if self._owns_async_client:
                    await self.llm.root_async_client.close()

    async def complete(self, schema: type[BaseModel], messages: list[BaseMessage]) -> BaseModel:
        """调用模型并返回已通过 schema 校验的对象。"""

        if self.llm is None:
            raise ProviderFailure(retryable=False, missing_config=True)
        try:
            # 要求 json_mode 并保留原始响应：LangChain 的解析器可能“修复”不完整 JSON，
            # 下面只信任原始 content，避免把修复后的对象当成模型真实输出。
            output = await self.llm.with_structured_output(schema, method="json_mode", include_raw=True).ainvoke(messages)
        # 429 和 5xx 是暂时性故障，可以重试；4xx 参数/鉴权错误重试也没用。
        except APIStatusError as exc:
            raise ProviderFailure(retryable=exc.status_code == 429 or exc.status_code >= 500) from None
        except APIConnectionError:
            raise ProviderFailure(retryable=True) from None
        # 输出被截断或被上游过滤，属于内容问题而不是网络问题，交给上层按无效输出重试。
        except (LengthFinishReasonError, ContentFilterFinishReasonError):
            raise ValueError("AI output was truncated or rejected by the upstream filter") from None
        except (TypeError, IndexError):
            # SDK/适配器在暴露原始 completion 之前会索引 choices，空 choices 会先抛 TypeError/IndexError；
            raise ValueError("Upstream completion envelope was malformed") from None
        # finish_reason=length 说明 JSON 没写完；空内容同样无法校验，直接判为无效输出。
        raw = output["raw"]
        if raw.response_metadata.get("finish_reason") == "length" or not isinstance(raw.content, str) or not raw.content:
            raise ValueError("AI output was empty, truncated, or did not match schema")
        # LangChain 的解析器会修补不完整/Markdown 包裹的 JSON；这里只信任完整的原始 JSON。
        data = json.loads(raw.content, parse_constant=_finite_json_number, parse_float=_finite_json_number)
        return schema.model_validate(data)
