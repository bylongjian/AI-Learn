"""MySQL 持久化层。

连接池懒加载；普通查询不开启事务，只有“读-判断-写”必须原子时才用事务。
所有数据库异常统一收敛成 50303，路由层不需要理解 aiomysql 的错误类型。
AI 生成过程绝不持有数据库事务：模型可能要几十秒，不能占着连接。
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import timezone
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import warnings

import aiomysql

from app.core.config import Settings
from app.core.errors import AppError
from app.models.quiz import Quiz
from app.models.report import Report, ReportRequest
from app.services.scoring import score_answers


def unavailable() -> AppError:
    """统一的“云端存储不可用”错误。"""

    return AppError(50303, "云端存储暂时不可用，请稍后重试", 503)


class Database:
    """连接池与事务上下文管理器。"""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._pool = None
        self._lock = asyncio.Lock()

    async def pool(self):
        """懒创建连接池；并发首次调用用锁串行化，避免建多个池。"""

        # 时间统一设为 UTC，避免服务器时区不同导致创建时间/截止时间错位。
        if not self.settings.mysql_user or not self.settings.mysql_database:
            raise unavailable()
        async with self._lock:
            if self._pool is None:
                self._pool = await aiomysql.create_pool(
                    host=self.settings.mysql_host, port=self.settings.mysql_port,
                    user=self.settings.mysql_user,
                    password=self.settings.mysql_password.get_secret_value() if self.settings.mysql_password else "",
                    db=self.settings.mysql_database, charset="utf8mb4", autocommit=True,
                    minsize=0, maxsize=10, connect_timeout=3, pool_recycle=300,
                    init_command="SET time_zone = '+00:00'",
                )
        return self._pool

    @asynccontextmanager
    async def connection(self, *, transaction=False):
        """借出一个连接；transaction=True 时自动 begin/commit/rollback。"""

        try:
            pool = await self.pool()
            # 获取连接最多等 10 秒，池耗尽时快速失败而不是把请求挂死。
            async with asyncio.timeout(10):
                async with pool.acquire() as conn:
                    if transaction:
                        await conn.begin()
                    try:
                        yield conn
                        if transaction:
                            await conn.commit()
                    except BaseException:
                        # 回滚是尽力而为：回滚本身失败时关闭连接，保留原始异常/取消。
                        if transaction and not conn.closed:
                            try:
                                await conn.rollback()
                            except BaseException:
                                conn.close()
                        raise
        except (aiomysql.Error, OSError, TimeoutError) as exc:
            raise unavailable() from None

    async def close(self):
        async with self._lock:
            if self._pool is not None:
                self._pool.close()
                await self._pool.wait_closed()
                self._pool = None


async def initialize_schema(database: Database):
    """执行建表脚本，并为旧版本数据库补齐新增的列/索引。"""

    # 建表脚本按分号切分；IF NOT EXISTS 的“已存在”警告在 MySQL 里很吵，先过滤掉。
    # 建表不会升级旧表，所以下面用 information_schema 做轻量迁移。
    sql = (Path(__file__).resolve().parent.parent / "sql" / "001_users.sql").read_text(encoding="utf-8")
    async with database.connection() as conn:
        async with conn.cursor() as cursor:
            for statement in sql.split(";"):
                if statement.strip():
                    with warnings.catch_warnings():
                        warnings.filterwarnings("ignore", message="Table '.*' already exists", category=aiomysql.Warning)
                        await cursor.execute(statement)
            # 只补缺失的结构：老库加索引、加 reference/generation 列；新库跳过。
            await cursor.execute("""SELECT INDEX_NAME FROM information_schema.STATISTICS
                WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='answer_records'
                AND COLUMN_NAME='user_id' AND SEQ_IN_INDEX=1 LIMIT 1""")
            if await cursor.fetchone() is None:
                await cursor.execute("ALTER TABLE answer_records ADD INDEX answer_user (user_id)")
            await cursor.execute("""SELECT COLUMN_NAME FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='quiz_sessions' AND COLUMN_NAME='reference'""")
            if await cursor.fetchone() is None:
                migration = Path(__file__).resolve().parent.parent / "sql" / "002_quiz_reference.sql"
                await cursor.execute(migration.read_text(encoding="utf-8").strip().rstrip(";"))
            knowledge_sql = Path(__file__).resolve().parent.parent / "sql" / "003_knowledge_base.sql"
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Table '.*' already exists", category=aiomysql.Warning)
                await cursor.execute(knowledge_sql.read_text(encoding="utf-8").strip().rstrip(";"))
            await cursor.execute("""SELECT COLUMN_NAME FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='quiz_sessions' AND COLUMN_NAME='generation'""")
            if await cursor.fetchone() is None:
                await cursor.execute("ALTER TABLE quiz_sessions ADD COLUMN generation JSON NULL")


def utc(value):
    """把数据库里的 naive UTC 时间转成前端使用的 ISO 8601（带 Z）。"""
    return value.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


def dump(value):
    """紧凑 JSON 序列化，保留中文，减小存储体积。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def selections(records):
    """把作答记录规范化成可比较的 (题目, 排序后的选项) 列表，用于幂等判断。"""
    return sorted((r["question_id"], sorted(r["selected_answers"])) for r in records)


def canonical_records(payload: ReportRequest):
    """以服务端题目答案为准重新计算 is_correct，不信任客户端传值。"""

    questions = {q.id: q for q in payload.questions}
    return [{**r.model_dump(), "is_correct": set(r.selected_answers) == set(questions[r.question_id].answer)}
            for r in payload.answer_records]


class UserRepository:
    """用户、题库、作答记录与报告的读写。"""

    def __init__(self, database: Database):
        self.database = database

    async def upsert_user(self, openid: str):
        """按 openid 幂等创建用户；已存在时取回原 id。"""

        # LAST_INSERT_ID(id) 让重复插入也能拿到已有主键。
        async with self.database.connection() as conn:
            async with conn.cursor() as cursor:
                await cursor.execute("INSERT INTO users (openid) VALUES (%s) ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)", (openid,))
                user_id = str(cursor.lastrowid)
        return await self.get_profile(user_id)

    async def get_profile(self, user_id: str):
        """读取个人资料与聚合统计（关卡数、答对题数、平均正确率）。"""

        # 左连接聚合：没有作答记录的新用户也会返回一行，统计值为 0。
        # 平均正确率按四舍五入取整；没有作答时为 None，前端显示占位符。
        async with self.database.connection() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute("""SELECT u.id,u.openid,u.nickname,u.avatar_url,u.total_xp,
                    COUNT(a.quiz_id) AS quiz_count, COALESCE(SUM(a.correct_count),0) AS correct_count,
                    COALESCE(SUM(a.total_questions),0) AS total_questions
                    FROM users u LEFT JOIN answer_records a ON a.user_id=u.id
                    WHERE u.id=%s GROUP BY u.id""", (user_id,))
                row = await cursor.fetchone()
        if row is None:
            raise AppError(40101, "请重新登录", 401)
        total = int(row.pop("total_questions"))
        correct = int(row["correct_count"])
        return {"id": str(row["id"]), "nickname": row["nickname"], "avatar_url": row["avatar_url"],
                "total_xp": int(row["total_xp"]), "quiz_count": int(row["quiz_count"]), "correct_count": correct,
                "average_accuracy": int((Decimal(correct * 100) / total).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) if total else None,
                "is_test": row["openid"].startswith("dev:")}

    async def update_profile(self, user_id: str, nickname: str, avatar_url: str):
        """更新昵称/头像并返回最新资料。"""
        async with self.database.connection() as conn:
            async with conn.cursor() as cursor:
                await cursor.execute("UPDATE users SET nickname=%s, avatar_url=%s WHERE id=%s", (nickname, avatar_url, user_id))
        return await self.get_profile(user_id)

    async def save_quiz(self, user_id: str, quiz: Quiz):
        """保存题库；文档出题时先锁定并确认文档仍处于 ready。"""

        # FOR UPDATE 防止“文档刚被删除/清理，题库却保存成功”的竞态。
        async with self.database.connection(transaction=True) as conn:
            async with conn.cursor() as cursor:
                if quiz.generation is not None:
                    await cursor.execute("SELECT status FROM kb_documents WHERE user_id=%s AND doc_id=%s FOR UPDATE", (user_id,quiz.generation.doc_id))
                    row = await cursor.fetchone()
                    if row is None or row[0] != "ready":
                        raise AppError(40903, "文档已不可用，请刷新知识库", 409)
                await cursor.execute("""INSERT INTO quiz_sessions (quiz_id,user_id,title,summary,user_input,questions,`reference`,generation)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (quiz.quiz_id, user_id, quiz.title, quiz.summary, quiz.user_input,
                            dump([q.model_dump() for q in quiz.questions]), dump(quiz.reference.model_dump()) if quiz.reference else None,
                            dump(quiz.generation.model_dump()) if quiz.generation else None))

    async def get_quiz(self, user_id: str, quiz_id: str):
        """读取题库详情、作答记录与报告；用户只能访问自己的数据。"""

        async with self.database.connection() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute("""SELECT q.*,a.records,r.report FROM quiz_sessions q
                    LEFT JOIN answer_records a ON a.quiz_id=q.quiz_id LEFT JOIN reports r ON r.quiz_id=q.quiz_id
                    WHERE q.user_id=%s AND q.quiz_id=%s""", (user_id, quiz_id))
                row = await cursor.fetchone()
        if row is None:
            raise AppError(40401, "未找到该练习", 404)
        quiz = {"quiz_id": row["quiz_id"], "source_type": "text", "title": row["title"], "summary": row["summary"],
                "user_input": row["user_input"], "questions": json.loads(row["questions"]),
                "reference": json.loads(row["reference"]) if row["reference"] else None,
                "generation": json.loads(row["generation"]) if row["generation"] else None}
        return {"quiz": quiz, "answer_records": json.loads(row["records"]) if row["records"] else [],
                "report": json.loads(row["report"]) if row["report"] else None, "created_at": utc(row["created_at"])}

    async def list_quizzes(self, user_id: str, page: int, page_size: int, search: str, status: str):
        """分页搜索题库，并返回全量/未完成/已完成三个计数。"""

        # 转义 LIKE 通配符，让搜索按“字面子串”匹配，而不是把 %/_ 当通配符。
        search_pattern = "%" + search.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        where = "q.user_id=%s AND q.title LIKE %s ESCAPE '!'"
        parameters = (user_id, search_pattern)
        join = "FROM quiz_sessions q LEFT JOIN answer_records a ON a.quiz_id=q.quiz_id"
        async with self.database.connection() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                # 先在不加状态过滤的条件下算三个计数，再为当前筛选追加条件。
                await cursor.execute(f"SELECT COUNT(*) AS all_count,COUNT(a.quiz_id) AS completed {join} WHERE {where}", parameters)
                counts = await cursor.fetchone()
                all_count, completed = int(counts["all_count"]), int(counts["completed"])
                totals = {"all": all_count, "pending": all_count - completed, "completed": completed}
                if status == "completed":
                    where += " AND a.quiz_id IS NOT NULL"
                elif status == "pending":
                    where += " AND a.quiz_id IS NULL"
                await cursor.execute(f"""SELECT q.quiz_id,q.title,JSON_LENGTH(q.questions) AS question_count,
                    a.correct_count,a.accuracy,q.created_at {join} WHERE {where}
                    ORDER BY q.created_at DESC,q.id DESC LIMIT %s OFFSET %s""", (*parameters, page_size, (page - 1) * page_size))
                rows = await cursor.fetchall()
        items = [{**row, "status": "completed" if row["accuracy"] is not None else "not-started", "created_at": utc(row["created_at"])} for row in rows]
        return {"items": items, "total": totals[status], "page": page, "page_size": page_size, "totals": totals}

    async def save_result(self, user_id: str, payload: ReportRequest, report: Report):
        """在事务里保存作答、报告并累加 XP；重复提交保持幂等。"""

        records = canonical_records(payload)
        score = score_answers(payload)
        async with self.database.connection(transaction=True) as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute("SELECT id FROM quiz_sessions WHERE quiz_id=%s AND user_id=%s FOR UPDATE", (payload.quiz_id, user_id))
                if await cursor.fetchone() is None:
                    raise AppError(40401, "未找到该练习", 404)
                await cursor.execute("SELECT a.records,r.report FROM answer_records a JOIN reports r ON r.quiz_id=a.quiz_id WHERE a.quiz_id=%s", (payload.quiz_id,))
                previous = await cursor.fetchone()
                # 已经提交过：选项完全一致就返回旧报告（网络重试）；不一致说明客户端状态过期。
                # 这样既保证幂等，又不会让用户改答案重复刷 XP。
                if previous:
                    if selections(json.loads(previous["records"])) != selections(records):
                        raise AppError(40901, "该练习已提交，请查看已保存的报告", 409)
                    return json.loads(previous["report"])
                await cursor.execute("""INSERT INTO answer_records (quiz_id,user_id,records,correct_count,total_questions,accuracy)
                    VALUES (%s,%s,%s,%s,%s,%s)""", (payload.quiz_id, user_id, dump(records), score.correct, score.total, score.accuracy))
                await cursor.execute("INSERT INTO reports (quiz_id,user_id,report) VALUES (%s,%s,%s)", (payload.quiz_id, user_id, dump(report.model_dump())))
                await cursor.execute("UPDATE users SET total_xp=total_xp+%s WHERE id=%s", (score.xp, user_id))
        return report.model_dump()
