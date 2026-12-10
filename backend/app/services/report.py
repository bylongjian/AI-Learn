"""学习报告服务。

先由 scoring 计算权威统计，再把统计和逐题作答交给模型生成叙述部分；
模型不能修改分数、XP 或知识点列表。
"""

import json
from app.core.content import ContentGuard
from app.llm.generation import ReliableGenerator
from app.models.report import Report, ReportNarrative, ReportRequest
from app.prompts.report import REPORT_PROMPT
from app.services.scoring import score_answers


class ReportService:
    """生成学习报告：服务端统计 + AI 总结/建议。"""

    def __init__(self, generator: ReliableGenerator, guard: ContentGuard):
        self.generator, self.guard = generator, guard

    async def generate(self, request: ReportRequest) -> Report:
        """计算成绩并生成报告叙述。"""

        self.guard.check(request.model_dump())
        # 先把统计算好并序列化给模型，模型只基于这些事实写文案。
        score = score_answers(request)
        # 把用户实际选择拼回题目，方便模型指出具体错在哪里。
        selections = {r.question_id: r.selected_answers for r in request.answer_records}
        answers = [{**q.model_dump(), "selected_answers": selections[q.id]} for q in request.questions]
        narrative = await self.generator.generate(ReportNarrative, REPORT_PROMPT, {
            "topic": request.topic, "stats": json.dumps(score.model_dump(), ensure_ascii=False),
            "answers": json.dumps(answers, ensure_ascii=False),
        })
        return Report(quiz_id=request.quiz_id, **score.model_dump(), **narrative.model_dump())
