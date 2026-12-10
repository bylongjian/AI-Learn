"""应用配置中心。

所有可调参数集中在这里，由 pydantic-settings 从环境变量和 backend/.env 读取；
字段名会自动映射为大写环境变量（如 deepseek_api_key -> DEEPSEEK_API_KEY）。
带 ge/le 的约束在进程启动时就校验，配置写错会直接启动失败，
而不是等到真正调用模型或数据库时才暴露。
"""

from typing import Literal
from pathlib import Path
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# 字段按用途分组：模型与外部服务、鉴权、数据库、知识库、超时预算、限流与安全。
class Settings(BaseSettings):
    """运行时配置集合；默认值面向本地开发，生产环境用环境变量覆盖。"""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")
    # ---- 运行环境与基础开关 ----
    # 未配置 DeepSeek Key 时，只有不依赖 AI 的健康检查可用。
    # SecretStr 让密钥在日志、异常和 repr 中显示为掩码，避免泄露。
    deepseek_api_key: SecretStr | None = None
    app_env: Literal["development", "test", "production"] = "development"
    dev_login_enabled: bool = False

    # ---- MySQL：账号、题库、作答记录与报告 ----
    # 不配置数据库时游客仍可学习，只是记录不能保存到云端。
    mysql_host: str = "127.0.0.1"
    mysql_port: int = Field(default=3306, ge=1, le=65535)
    mysql_user: str | None = None
    mysql_password: SecretStr | None = None
    mysql_database: str | None = None

    # ---- 登录令牌 ----
    # 生产环境必须设置足够随机的 jwt_secret；缺失时登录接口会返回 50302。
    jwt_secret: SecretStr | None = None
    jwt_expire_seconds: int = Field(default=604800, ge=60, le=2592000)

    # ---- 微信小程序登录 ----
    wechat_app_id: str | None = None
    wechat_app_secret: SecretStr | None = None

    # ---- DeepSeek 模型与 Tavily 检索 ----
    deepseek_model: str = "deepseek-flash"
    deepseek_base_url: str = "https://api.deepseek.com"
    generation_timeout_seconds: float = Field(default=45, gt=0, le=45)
    generation_retries: int = Field(default=1, ge=0, le=2)
    tavily_api_key: SecretStr | None = None
    enable_web_search: bool = True
    dashscope_api_key: SecretStr | None = None
    dashscope_base_url: str = ""
    dashscope_embedding_model: str = "text-embedding-v4"
    kb_embedding_dimensions: int = Field(default=1024, ge=64, le=2048)

    # ---- 私有知识库 ----
    # 上传文档的大小、数量、切片、检索条数和各阶段超时都在这里统一限制。
    chroma_persist_dir: Path = Path(__file__).resolve().parents[2] / "data/chroma"
    kb_upload_dir: Path = Path(__file__).resolve().parents[2] / "data/uploads"
    kb_max_documents_per_user: int = Field(default=10, ge=1, le=10)
    kb_max_file_size_mb: int = Field(default=10, ge=1, le=10)
    kb_process_timeout_seconds: float = Field(default=180, gt=0, le=180)
    kb_retrieval_timeout_seconds: float = Field(default=8, gt=0, le=8)
    kb_chunk_size: int = Field(default=1000, ge=100, le=1000)
    kb_chunk_overlap: int = Field(default=150, ge=0)
    kb_retrieve_top_k: int = Field(default=4, ge=1, le=5)
    kb_embedding_batch_size: int = Field(default=2, ge=1, le=10)
    kb_process_concurrency: int = Field(default=2, ge=1, le=2)

    # 出题分两段计时：先准备资料，再生成题目并做依据审核。
    # 校验器要求两段之和小于整个请求的上限，给最后写数据库留出时间。
    knowledge_timeout_seconds: float = Field(default=25, gt=0, le=45)
    quiz_build_timeout_seconds: float = Field(default=25, gt=0, le=45)
    quiz_request_timeout_seconds: float = Field(default=55, gt=0, le=55)
    knowledge_max_tool_calls: int = Field(default=4, ge=1, le=4)
    knowledge_max_context_chars: int = Field(default=12000, ge=1000, le=12000)

    # ---- 限流、请求体与跨域 ----
    # 限流是单进程内存实现，多实例部署时需要换成 Redis 等共享存储。
    rate_limit_requests: int = Field(default=20, ge=1, le=10000)
    rate_limit_window_seconds: float = Field(default=60, gt=0)
    rate_limit_max_clients: int = Field(default=1024, ge=1, le=100000)
    max_body_bytes: int = Field(default=65536, ge=1, le=1048576)
    cors_origins: list[str] = ["http://localhost:10086", "http://127.0.0.1:10086"]

    # 本地敏感词兜底，只拦截明确配置的词，不等同于完整的内容审核服务。
    blocked_terms: list[str] = ["儿童色情", "炸弹制作教程"]

    @model_validator(mode="after")

    # ---- 启动期一致性校验 ----
    # 开发登录是测试后门，必须确保它不会随配置误入生产环境。
    def validate_development_login(self):
        """禁止在非 development 环境开启测试登录。"""
        if self.dev_login_enabled and self.app_env != "development":
            raise ValueError("Development login is allowed only in development")
        return self

    @model_validator(mode="after")
    def validate_quiz_budgets(self):
        """确保资料准备 + 题目生成两段耗时不会吃满整个请求超时。"""
        if self.knowledge_timeout_seconds + self.quiz_build_timeout_seconds >= self.quiz_request_timeout_seconds:
            raise ValueError("Quiz stages must leave time for storage within the request deadline")
        return self

    @model_validator(mode="after")
    def validate_chunks(self):
        """切片重叠必须小于切片长度，否则文本切分会无法推进。"""
        if self.kb_chunk_overlap >= self.kb_chunk_size:
            raise ValueError("Chunk overlap must be smaller than chunk size")
        return self

    @field_validator("chroma_persist_dir", "kb_upload_dir")
    @classmethod

    # 相对路径统一解析到 backend/ 目录，避免从不同工作目录启动时把数据写到别处。
    def knowledge_path(cls, value: Path) -> Path:
        """把知识库目录固定到 backend/ 下，并转成绝对路径。"""
        return (Path(__file__).resolve().parents[2] / value).resolve()

    @field_validator("dashscope_base_url")
    @classmethod
    def embedding_url(cls, value: str) -> str:
        """只接受真实的 HTTPS 地址；模板占位符和空协议头都在启动时报错。"""
        if value and (not value.startswith("https://") or "{" in value):
            raise ValueError("Set a real HTTPS Model Studio workspace URL")
        return value.rstrip("/")

    @field_validator("deepseek_base_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        """校验 DeepSeek 服务地址并去掉末尾斜杠，便于后续拼接路径。"""
        if not value.startswith(("https://", "http://")):
            raise ValueError("DeepSeek base URL must use HTTP(S)")
        return value.rstrip("/")
