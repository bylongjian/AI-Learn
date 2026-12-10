"""成绩计算（纯函数，无 IO）。

准确率、XP、掌握/薄弱知识点都在服务端计算，AI 只负责写总结。
这样同一份作答在本地和云端得到完全相同的数字。
"""

from app.models.report import ReportRequest, Score


def accuracy_percent(correct: int, total: int) -> int:
    """四舍五入到整数百分比，不引入浮点误差。"""

    # (correct*200 + total) // (2*total) 等价于 round(correct*100/total)，
    # 用整数运算避免 0.5 边界上的浮点偏差。
    return (correct * 200 + total) // (2 * total)


def score_answers(request: ReportRequest) -> Score:
    """按题目顺序计算正确数、XP 和知识点掌握情况。"""

    # 选中的选项集合与标准答案集合完全相等才算答对（多选少选都算错）。
    records = {r.question_id: r for r in request.answer_records}
    correct = 0
    mastered, weak = [], []
    for question in request.questions:
        is_correct = set(records[question.id].selected_answers) == set(question.answer)
        correct += int(is_correct)
        points = mastered if is_correct else weak
        if question.knowledge_point not in points:
            points.append(question.knowledge_point)
    # 同一知识点只要错过一次就仍算薄弱，不从掌握列表里重复计入。
    return Score(accuracy=accuracy_percent(correct, len(request.questions)), correct=correct,
                 total=len(request.questions), xp=correct * 10,
                 mastered_points=[point for point in mastered if point not in weak], weak_points=weak)
