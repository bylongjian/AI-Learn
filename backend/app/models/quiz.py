"""题库相关的请求与响应模型。

这一层同时承担“对外契约”和“AI 输出校验”：
字段约束、选项数量、答案类型、题目 id 唯一性都在这里保证，
所以下游 service 可以假定拿到的题目结构一定合法。
"""

import re
from typing import Literal
from pydantic import Field, field_validator, model_validator
from app.models.base import StrictModel, Text
from app.models.knowledge import QuestionSources, QuizReference
from app.models.document import QuizGeneration

Choice = Literal["A", "B", "C", "D"]
Difficulty = Literal["easy", "medium", "hard"]


class QuizRequest(StrictModel):
    """一次出题请求：主题/正文、题量、难度、可选领域补充和文档 id。"""

    user_input: str = Field(min_length=1, max_length=2000)
    question_count: int = Field(default=5, ge=3, le=5)
    difficulty: Literal["mixed", "easy", "medium", "hard"] = "mixed"
    topic_context: str | None = Field(default=None, min_length=1, max_length=200)
    doc_id: str | None = Field(default=None,pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')

    # 拒绝控制字符，统一换行符，并去掉首尾空白；空内容直接报错。
    @field_validator("user_input")
    @classmethod
    def clean_input(cls, value: str) -> str:
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", value):
            raise ValueError("Text contains unsupported control characters")
        value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not value:
            raise ValueError("Please enter learning content")
        return value

    @field_validator("topic_context")
    @classmethod
    def clean_context(cls, value: str | None) -> str | None:
        """领域补充沿用正文的清洗规则，但允许为空。"""
        return cls.clean_input(value) if value is not None else None


class Option(StrictModel):
    key: Choice
    text: Text


class Question(StrictModel):
    """一道题：题型、题干、选项、答案、讲解、知识点与难度。"""

    id: Text
    type: Literal["single", "multiple", "judge"]
    stem: Text
    options: list[Option] = Field(min_length=2, max_length=4)
    answer: list[Choice] = Field(min_length=1, max_length=4)
    explanation: Text
    knowledge_point: Text
    difficulty: Difficulty

    # 选项与答案的对应关系在模型层强制检查，避免生成“答案指向不存在的选项”。
    @model_validator(mode="after")
    def consistent_options(self):
        """校验选项键、答案键、答案数量是否与题型匹配。"""

        keys = [option.key for option in self.options]
        expected = set("AB" if self.type == "judge" else "ABCD")
        if len(keys) != len(expected) or set(keys) != expected:
            raise ValueError("Question must have unique A-D (judge A-B) options")
        if len(set(self.answer)) != len(self.answer) or not set(self.answer) <= expected:
            raise ValueError("Answers must be unique valid option keys")
        if self.type == "multiple" and len(self.answer) < 2:
            raise ValueError("Multiple-choice question needs at least two answers")
        if self.type != "multiple" and len(self.answer) != 1:
            raise ValueError("Single/judge question needs exactly one answer")
        return self


class QuizContent(StrictModel):
    """模型直接生成的题组，不含服务端补充的 quiz_id 等字段。"""

    title: Text
    summary: Text
    questions: list[Question] = Field(min_length=3, max_length=5)

    @model_validator(mode="after")
    def unique_ids(self):
        if len({q.id for q in self.questions}) != len(self.questions):
            raise ValueError("Question IDs must be unique")
        return self


class Quiz(QuizContent):
    """对前端返回的完整题库：题组 + 服务端生成的 id、来源引用与生成说明。"""

    quiz_id: Text
    source_type: Literal["text"] = "text"
    user_input: Text
    reference: QuizReference | None = None
    generation: QuizGeneration | None = None

    @model_validator(mode="after")
    def reference_matches_questions(self):
        """引用里的题目关联必须恰好覆盖本套题的所有题目。"""

        if self.reference is not None and {item.question_id for item in self.reference.question_sources} != {q.id for q in self.questions}:
            raise ValueError("Reference associations must cover this quiz's questions")
        return self


class GroundedQuizContent(QuizContent):
    """带来源关联的题组：每题都要标注它依据了哪些资料片段。"""

    question_sources: list[QuestionSources] = Field(min_length=3, max_length=5)

    @model_validator(mode="after")
    def all_questions_have_sources(self):
        """确保每道题有且只有一条来源关联，防止漏标或重复。"""

        expected = {question.id for question in self.questions}
        actual = [item.question_id for item in self.question_sources]
        if len(set(actual)) != len(actual) or set(actual) != expected:
            raise ValueError("Evidence must cover every question exactly once")
        return self
