"""资料与依据模型。

collector、审核器、题库引用和前端展示都复用这里的结构。
核心约束是：来源必须有真实出处（网页 URL / 用户正文 / 文档片段），
并且“已就绪、需澄清、资料不足”三种状态不能互相矛盾。
"""

from datetime import date, datetime, timezone
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator, model_serializer

from app.models.base import StrictModel, Text


class KnowledgeSource(StrictModel):
    """一条可引用的资料片段，id 固定为 s1..s5。"""

    id: str = Field(pattern=r"^s[1-5]$")
    kind: Literal["web", "user_text", "document"]
    title: str = Field(min_length=1, max_length=300)
    url: str | None = Field(default=None, max_length=2000)
    published_at: str | None = Field(default=None, max_length=64)
    excerpt: str = Field(min_length=1, max_length=2000)
    doc_id: str | None = None
    chunk_id: str | None = None
    page: int | None = Field(default=None,ge=1)

    # 文档专属字段为空时不输出，保持网页/用户正文的 JSON 简洁。
    @model_serializer(mode='wrap')
    def serialize_source(self,handler):
        result = handler(self)
        for key in ('doc_id','chunk_id','page'):
            if result[key] is None:
                result.pop(key)
        return result

    # 发布日期允许“只有日期”或完整 ISO 时间，但必须是可解析的真实时间。
    @field_validator("published_at")
    @classmethod
    def known_date(cls, value):
        if value is not None:
            try:
                date.fromisoformat(value)
            except ValueError:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value

    # 不同来源类型允许的字段不同：
    # - 网页必须有公开 URL，且不能带账号密码；
    # - 用户正文和文档不能伪造 URL/发布日期；
    # - 文档必须带真实 doc_id/chunk_id，才能回溯到具体片段。
    @model_validator(mode="after")
    def source_kind(self):
        if self.kind in {"user_text","document"} and (self.url is not None or self.published_at is not None):
            raise ValueError("User text has no independently verified URL or publication date")
        if self.kind == 'document' and (not self.doc_id or not self.chunk_id):
            raise ValueError('Document source requires its actual document and chunk identifiers')
        if self.kind != 'document' and any(value is not None for value in (self.doc_id,self.chunk_id,self.page)):
            raise ValueError('Only document sources have document metadata')
        if self.kind == "web" and not self.url:
            raise ValueError("Web evidence needs a URL")
        if self.kind == "web":
            parts = urlsplit(self.url)
            if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None or parts.password is not None:
                raise ValueError("Web evidence needs a public HTTP(S) URL without credentials")
        if not self.excerpt.strip() or not self.title.strip():
            raise ValueError("Empty source")
        return self


class DomainOption(StrictModel):
    label: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=1, max_length=150)
    source_ids: list[str] = Field(min_length=1, max_length=5)


class QuestionSources(StrictModel):
    question_id: Text
    source_ids: list[str] = Field(min_length=1, max_length=5)

    @field_validator("source_ids")
    @classmethod
    def unique(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Duplicate source associations")
        return value


def check_sources(sources):
    identifiers = {source.id for source in sources}
    if len(identifiers) != len(sources):
        raise ValueError("Duplicate source IDs")
    return identifiers


class PreparedKnowledge(StrictModel):
    """资料准备结果：ready 可直接出题，clarification 需用户选领域，insufficient 需补充。"""

    status: Literal["ready", "clarification", "insufficient"]
    topic: Text
    retrieved_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    sources: list[KnowledgeSource] = Field(default_factory=list, max_length=5)
    options: list[DomainOption] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def consistent_state(self):
        """校验状态与字段的一致性：ready 必须无待选项，clarification 必须有 2-4 个选项。"""

        identifiers = check_sources(self.sources)
        if self.status == "ready" and (not identifiers or self.options):
            raise ValueError("Ready state needs evidence and no unresolved options")
        if self.status == "clarification":
            if not 2 <= len(self.options) <= 4 or len({option.label for option in self.options}) != len(self.options):
                raise ValueError("Clarification needs distinct options")
            if any(not set(option.source_ids) <= identifiers for option in self.options):
                raise ValueError("Unknown option sources")
        elif self.options:
            raise ValueError("Only clarification has options")
        return self


class QuizReference(StrictModel):
    """随题库一起保存的引用快照，保证以后回看时来源不丢失。"""

    topic: Text
    retrieved_at: str
    sources: list[KnowledgeSource] = Field(min_length=1, max_length=5)
    question_sources: list[QuestionSources] = Field(min_length=3, max_length=5)

    @field_validator("retrieved_at")
    @classmethod
    def aware_time(cls, value):
        """资料获取时间必须带时区，避免跨时区展示时产生歧义。"""
        if datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() is None:
            raise ValueError("Retrieval time must include timezone")
        return value

    @model_validator(mode="after")
    def valid_associations(self):
        identifiers = check_sources(self.sources)
        if len({item.question_id for item in self.question_sources}) != len(self.question_sources):
            raise ValueError("Duplicate question associations")
        if any(not set(item.source_ids) <= identifiers for item in self.question_sources):
            raise ValueError("Unknown source association")
        return self


# 审核器对每个采用来源的判断：是否直接来源、独立出处是谁。
class SourceReview(StrictModel):
    source_id: str
    primary: bool
    independent_origin: Text


class InputAssessment(StrictModel):
    is_material: bool
    needs_external_verification: bool


# 审核模型的输出，字段与 ASSESSMENT_PROMPT 中的要求一一对应。
class KnowledgeDecision(StrictModel):
    status: Literal["ready", "clarification", "insufficient"]
    reason: str = Field(default="", max_length=300, description="简要说明材料为何足够、需要确认领域或仍然不足；只解释实际资料中的依据。")
    topic: Text
    source_ids: list[str] = Field(max_length=5)
    options: list[DomainOption] = Field(max_length=4)
    reviews: list[SourceReview] = Field(max_length=5)
    freshness_supported: bool
    conflict_free: bool


class EvidenceQuote(StrictModel):
    source_id: str
    quote: str = Field(min_length=1, max_length=2000)


class QuestionReview(StrictModel):
    question_id: Text
    passed: bool
    issue: str = Field(max_length=300)
    evidence: list[EvidenceQuote] = Field(max_length=5)


# 逐题依据审核结果；evidence 中的 quote 必须是原文连续子串。
class EvidenceReview(StrictModel):
    questions: list[QuestionReview] = Field(min_length=3, max_length=5)
