"""私有文档的数据库操作。

负责归属校验、配额、生命周期状态（processing/ready/failed/deleting/delete_failed）
以及清理标记；文件内容和向量不在这里，只在状态层面协调。
"""

from datetime import datetime, timedelta, timezone

import aiomysql

from app.core.errors import AppError
from app.models.document import KnowledgeDocument


def document_row(row):
    """把数据库行转成模型；MySQL 返回 naive datetime，这里补上 UTC 时区。"""

    row["user_id"] = str(row["user_id"])
    for name in ("created_at", "updated_at", "deadline_at"):
        row[name] = row[name].replace(tzinfo=timezone.utc)
    return KnowledgeDocument(**row)


class KnowledgeRepository:
    """文档元数据的仓储层。"""

    def __init__(self, database):
        self.database = database

    async def create(self, user_id, doc_id, name, file_type, size, profile, timeout, *, limit=10):
        """在配额内创建文档记录，并写入处理截止时间。"""

        # 锁用户行再数数量，避免并发上传同时通过配额检查。
        deadline = (datetime.now(timezone.utc) + timedelta(seconds=timeout)).replace(tzinfo=None)
        async with self.database.connection(transaction=True) as conn:
            async with conn.cursor() as cursor:
                await cursor.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (user_id,))
                if await cursor.fetchone() is None:
                    raise AppError(40101, "请重新登录", 401)
                await cursor.execute("SELECT COUNT(*) FROM kb_documents WHERE user_id=%s", (user_id,))
                if (await cursor.fetchone())[0] >= limit:
                    raise AppError(40904, f"最多保存 {limit} 篇文档，请先删除现有文档", 409)
                await cursor.execute("""INSERT INTO kb_documents
                    (doc_id,user_id,file_name,file_type,file_size,embedding_profile,deadline_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""", (doc_id,user_id,name,file_type,size,profile,deadline))
        return await self.get(user_id, doc_id)

    async def get(self, user_id, doc_id, *, ready=False):
        """按用户 + 文档 id 读取；ready=True 时要求文档已就绪。"""

        async with self.database.connection() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute("SELECT * FROM kb_documents WHERE user_id=%s AND doc_id=%s", (user_id, doc_id))
                row = await cursor.fetchone()
        if row is None:
            raise AppError(40401, "未找到该文档", 404)
        doc = document_row(row)
        if ready and doc.status != "ready":
            raise AppError(40903, "文档尚未就绪或已开始删除，请刷新知识库", 409)
        return doc

    async def list(self, user_id):
        """列出用户全部文档，最新上传在前。"""

        async with self.database.connection() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute("SELECT * FROM kb_documents WHERE user_id=%s ORDER BY created_at DESC,doc_id DESC", (user_id,))
                return [document_row(row) for row in await cursor.fetchall()]

    async def ready(self, doc, count):
        """条件更新为 ready：只有仍在 processing 且未过截止时间才生效。"""

        # 用 rowcount 判断是否真的更新成功，防止超时后才完成的处理把状态“复活”。
        async with self.database.connection() as conn:
            async with conn.cursor() as cursor:
                await cursor.execute("""UPDATE kb_documents SET status='ready',chunk_count=%s
                    WHERE doc_id=%s AND user_id=%s AND status='processing' AND deadline_at>UTC_TIMESTAMP(6)""", (count,doc.doc_id,doc.user_id))
                return cursor.rowcount == 1

    async def fail(self, doc, code, message):
        """把 processing 记录标记为 failed，并留下清理标记。"""
        async with self.database.connection() as conn:
            async with conn.cursor() as cursor:
                await cursor.execute("""UPDATE kb_documents SET status='failed',error_code=%s,error_message=%s,cleanup_pending=TRUE
                    WHERE doc_id=%s AND user_id=%s AND status='processing'""", (code,message,doc.doc_id,doc.user_id))

    async def start_delete(self, user_id, doc_id):
        """标记为 deleting；先确认文档属于该用户。"""

        await self.get(user_id, doc_id)
        async with self.database.connection() as conn:
            async with conn.cursor() as cursor:
                await cursor.execute("""UPDATE kb_documents SET status='deleting',cleanup_pending=TRUE,error_code=NULL,error_message=NULL
                    WHERE user_id=%s AND doc_id=%s""", (user_id,doc_id))
        return await self.get(user_id, doc_id)

    async def cleanup_result(self, doc, *, success):
        """记录清理结果：成功则清除标记，失败则进入可重试状态。"""

        # 失败时只在 deleting/delete_failed 之间流转，不覆盖其他状态。
        async with self.database.connection() as conn:
            async with conn.cursor() as cursor:
                if success:
                    await cursor.execute("UPDATE kb_documents SET cleanup_pending=FALSE WHERE user_id=%s AND doc_id=%s", (doc.user_id,doc.doc_id))
                else:
                    await cursor.execute("""UPDATE kb_documents SET cleanup_pending=TRUE,
                        status=IF(status IN ('deleting','delete_failed'),'delete_failed',status),
                        error_message=IF(status='delete_failed','文档清理未完成，请重试删除',error_message)
                        WHERE user_id=%s AND doc_id=%s""", (doc.user_id,doc.doc_id))

    async def remove(self, doc):
        """物理删除已清理完成的记录；状态限制防止误删活跃文档。"""
        async with self.database.connection() as conn:
            async with conn.cursor() as cursor:
                await cursor.execute("DELETE FROM kb_documents WHERE doc_id=%s AND user_id=%s AND status IN ('deleting','delete_failed')", (doc.doc_id,doc.user_id))

    async def pending(self):
        """找出需要恢复处理的记录：处理中、删除中或仍有清理标记的。"""
        async with self.database.connection() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cursor:
                await cursor.execute("SELECT * FROM kb_documents WHERE status IN ('processing','deleting','delete_failed') OR cleanup_pending=TRUE")
                return [document_row(row) for row in await cursor.fetchall()]
