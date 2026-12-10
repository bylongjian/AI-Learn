"""私有文档与“本次出题依据”的模型。

KnowledgeDocument 是数据库行的映射；user_id、向量配置、截止时间等
只用于服务端判断，序列化时排除，不返回给前端。
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from app.models.base import StrictModel

DocumentStatus = Literal["processing", "ready", "failed", "deleting", "delete_failed"]


class KnowledgeDocument(BaseModel):
    """一份已上传文档的元数据与处理状态。"""

    model_config = ConfigDict(extra="forbid")
    doc_id: str
    # 以下字段只在服务端使用：归属校验、向量配置比对、清理截止时间。
    user_id: str = Field(exclude=True)
    file_name: str
    file_type: str
    file_size: int
    status: DocumentStatus
    chunk_count: int = 0
    embedding_profile: str = Field(exclude=True)
    error_code: str | None = None
    error_message: str | None = None
    cleanup_pending: bool = Field(default=False, exclude=True)
    created_at: datetime
    updated_at: datetime
    deadline_at: datetime = Field(exclude=True)



# 记录这次题目到底依据了什么，供前端明确提示“已核实/模型兜底”。
class QuizGeneration(StrictModel):
    """出题依据说明：模式、关联文档、降级原因和给用户看的文案。"""

    mode: Literal["document", "document_web", "web_fallback", "model_fallback"]
    doc_id: str
    doc_name: str = Field(min_length=1, max_length=255)
    reason: Literal["document_insufficient", "document_unavailable", "web_insufficient", "web_unavailable", "preparation_timeout"] | None = None
    message: str = Field(min_length=1, max_length=300)
