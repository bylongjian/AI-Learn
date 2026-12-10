"""题目依据复核。

模型生成题目后，再由另一个提示词逐题审核；
服务端不只相信审核结论，还会检查：
1) 每道题都被审核到；2) 引用的来源确实关联到该题；
3) 引用的 quote 是资料 excerpt 的连续子串。
任何一项不满足都视为本次生成失败，触发重试或报错。
"""

from app.models.knowledge import EvidenceReview
from app.prompts.evidence import EVIDENCE_PROMPT


class EvidenceService:
    """调用审核模型，并对返回的引用做严格校验。"""

    def __init__(self, generator):
        self.generator = generator

    async def check(self, content, knowledge):
        """返回 (是否通过, 失败原因)；原因是给下一次生成看的修正提示。"""

        result = await self.generator.generate(EvidenceReview, EVIDENCE_PROMPT,
            {"context": knowledge.model_dump_json(), "quiz": content.model_dump_json()})
        sources = {source.id: source for source in knowledge.sources}
        associations = {item.question_id: set(item.source_ids) for item in content.question_sources}
        actual = [review.question_id for review in result.questions]
        # 审核结果必须一题一条，不能漏题、重复或凭空多出题目。
        if len(set(actual)) != len(actual) or set(actual) != set(associations):
            return False, "审核结果未覆盖全部题目"
        for review in result.questions:
            if not review.passed:
                return False, review.issue or "题目未得到资料支持"
            if not review.evidence:
                return False, "审核没有提供原文依据"
            for evidence in review.evidence:
                source = sources.get(evidence.source_id)
                # 引用必须同时满足：来源存在、属于该题关联的来源、quote 非空且是原文子串。
                # 用 in 做连续子串检查，能挡住模型改写、拼接和编造的引文。
                if (source is None or evidence.source_id not in associations[review.question_id]
                        or not evidence.quote.strip() or evidence.quote not in source.excerpt):
                    return False, "审核引用不是对应资料中的原文"
        return True, ""
