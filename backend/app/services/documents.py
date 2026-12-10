"""私有文档的生命周期管理。

上传 -> 解析 -> 向量化 -> 就绪；删除/失败/超时都要清理文件与向量。
实现上的关键点：解析放到独立子进程，避免 PDF 解析卡死主进程；
后台任务有截止时间，服务重启后由维护循环回收中断的记录。
"""

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from uuid import uuid4
from weakref import WeakValueDictionary

from app.core.errors import AppError
from app.services.document_parser import parse_upload, DocumentParseError
from app.services.vectors import RetrievalUnavailable

logger = logging.getLogger(__name__)


class DocumentService:
    """管理上传、后台处理、清理与重启恢复。"""

    def __init__(self, settings, repository, vectors):
        self.settings, self.repository, self.vectors = settings, repository, vectors
        # 处理并发度限制为 2：PDF 解析和向量化都吃 CPU/网络，过多会拖慢整体。
        # processing/cleaning/admitting 记录内存中的进行中任务，避免重复处理或误删临时文件。
        self.semaphore = asyncio.Semaphore(settings.kb_process_concurrency)
        self.jobs = set()
        self.processing = {}
        self.locks = WeakValueDictionary()
        self.cleaning = set()
        self.admitting = set()
        self.maintenance = None

    def _track(self, coroutine):
        """把后台任务登记下来，异常只记类型，不让任务悄悄消失。"""

        task = asyncio.create_task(coroutine)
        self.jobs.add(task)
        def finished(done):
            self.jobs.discard(done)
            if not done.cancelled() and done.exception() is not None:
                error = done.exception()
                logger.error('document background task failed; category=%s',type(error).__name__)
        task.add_done_callback(finished)
        return task

    def _lock(self, doc_id):
        """同一文档的处理/清理共用一把锁，避免并发写文件或向量库。"""
        return self.locks.setdefault(doc_id,asyncio.Lock())

    def _path(self, doc):
        """上传文件按 doc_id 落盘，扩展名来自已校验的允许列表。"""
        return self.settings.kb_upload_dir / (doc.doc_id + doc.file_type)

    async def upload(self, user_id, upload):
        """流式接收上传，先写临时文件，再登记数据库并启动后台处理。"""

        path = None
        accepted = False
        try:
            # 只取文件名部分并去掉控制字符，防止路径穿越和标题里的不可见字符。
            name = re.sub(r'[\x00-\x1f\x7f]','',Path((upload.filename or '').replace('\\','/')).name).strip()[:255]
            extension = Path(name).suffix.lower()
            if not name or extension not in {'.pdf','.docx','.md','.txt'}:
                raise AppError(42201,'请上传 PDF、DOCX、Markdown 或 TXT 文件',422)
            if not self.vectors.configured():
                raise AppError(50304,'知识库向量化尚未配置，请联系服务维护者',503)
            self.settings.kb_upload_dir.mkdir(parents=True,exist_ok=True)
            doc_id = str(uuid4())
            self.admitting.add(doc_id)
            path = self.settings.kb_upload_dir / (doc_id + extension)
            size = 0
            with path.open('xb') as target:
                while data := await upload.read(65536):
                    size += len(data)
                    if size > self.settings.kb_max_file_size_mb * 1024 * 1024:
                        raise AppError(41301,'文件超过大小上限，请上传 10MB 以内的文档',413)
                    target.write(data)
            # 空文件没有可解析文本，直接拒绝；超限会在写入过程中立即中断。
            if size == 0:
                raise AppError(42201,'文件没有内容，请重新选择',422)
            # 数据库里同时记录向量配置指纹和截止时间；配额检查在仓储层用行锁完成。
            doc = await self.repository.create(user_id,doc_id,name,extension,size,self.vectors.profile,
                self.settings.kb_process_timeout_seconds,limit=self.settings.kb_max_documents_per_user)
            accepted = True
            self.processing[doc_id] = self._track(self._run(doc))
            return doc
        except OSError:
            raise AppError(50304,'知识库临时存储不可用，请稍后重试',503) from None
        finally:
            # 无论成功失败都关闭上传句柄；未被接受的半成品文件要删掉，避免占空间。
            await upload.close()
            if path is not None and not accepted:
                path.unlink(missing_ok=True)
            if path is not None:
                self.admitting.discard(path.stem)

    async def _work(self, doc):
        """真正的处理：解析文本 -> 写入向量库 -> 标记 ready。"""

        async with self.semaphore, self._lock(doc.doc_id):
            # 解析和向量化都要在文档截止时间前完成；超时就不再把记录标成 ready。
            remaining = (doc.deadline_at-datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                raise TimeoutError()
            chunks = await parse_upload(self._path(doc),chunk_size=self.settings.kb_chunk_size,
                overlap=self.settings.kb_chunk_overlap,timeout=remaining)
            await self.vectors.add(doc,chunks)
            if not await self.repository.ready(doc,len(chunks)):
                raise TimeoutError()

    async def _run(self, doc):
        """等待 _work 完成；超时/失败时先写终态，再取消任务并清理。"""

        work = asyncio.create_task(self._work(doc))
        try:
            remaining = max(0,(doc.deadline_at-datetime.now(timezone.utc)).total_seconds())
            done,_ = await asyncio.wait({work},timeout=remaining)
            # 先发布 failed 状态再去取消：即使原生写入卡住，前端也能看到明确结果。
            if not done:
                await self.repository.fail(doc,'processing_timeout','文档处理超时，请删除后重新上传')
                work.cancel()
                await asyncio.gather(work,return_exceptions=True)
                await self._cleanup(doc)
            else:
                try:
                    work.result()
                # 区分“用户文件问题”“向量服务问题”和“存储问题”，给出不同的可操作提示。
                except (DocumentParseError,RetrievalUnavailable,OSError,TimeoutError) as exc:
                    code = 'processing_timeout' if isinstance(exc,TimeoutError) else 'processing_failed'
                    message = '文档处理超时，请删除后重新上传' if isinstance(exc,TimeoutError) else (
                        str(exc) if isinstance(exc,(DocumentParseError,RetrievalUnavailable)) else '文档存储失败，请稍后重试')
                    await self.repository.fail(doc,code,message[:300])
                    await self._cleanup(doc)
        finally:
            work.cancel()
            await asyncio.gather(work,return_exceptions=True)
            self.processing.pop(doc.doc_id,None)

    async def _cleanup(self, doc):
        """删除向量、临时文件和数据库记录；失败时保留记录以便重试。"""

        async with self._lock(doc.doc_id):
            # 向量和文件都要清干净才算成功；任何一步失败都保留 cleanup_pending。
            success = True
            try:
                await self.vectors.delete(doc)
            except RetrievalUnavailable:
                success = False
            try:
                self._path(doc).unlink(missing_ok=True)
                self._path(doc).with_suffix('.chunks.jsonl').unlink(missing_ok=True)
            except OSError:
                success = False
            if success:
                # 并发删除可能已把 failed 记录改成 deleting；remove 只删这两种状态，避免误删活跃文档。
                await self.repository.remove(doc)
            await self.repository.cleanup_result(doc,success=success)

    async def delete(self, user_id, doc_id):
        """标记删除并异步清理；同一文档只启动一个清理任务。"""

        doc = await self.repository.start_delete(user_id,doc_id)
        if doc_id not in self.cleaning:
            self.cleaning.add(doc_id)
            self._track(self._delete(doc))
        return doc

    async def _delete(self, doc):
        """取消正在处理的任务（如果有），再执行清理。"""

        try:
            running = self.processing.get(doc.doc_id)
            if running is not None:
                running.cancel()
                await asyncio.gather(running,return_exceptions=True)
            await self._cleanup(doc)
        finally:
            self.cleaning.discard(doc.doc_id)

    async def recover(self):
        """服务启动/周期巡检：回收中断的处理记录和遗留临时文件。"""

        for doc in await self.repository.pending():
            if doc.doc_id in self.processing or doc.doc_id in self.cleaning or doc.doc_id in self.admitting:
                continue
            # 进程重启后内存任务已丢失，processing 记录不可能再完成，直接标失败并清理。
            if doc.status == 'processing':
                await self.repository.fail(doc,'processing_interrupted','服务重启或处理中断，请删除后重新上传')
            await self._cleanup(doc)
        directory = self.settings.kb_upload_dir
        if directory.exists():
            for path in directory.iterdir():
                if not path.is_file() or path.name.split('.')[0] in self.processing or path.name.split('.')[0] in self.admitting:
                    continue
                # 超过 3 分钟仍无人认领的文件视为上次崩溃的残留；
                # 用 mtime 而不是创建时间，避免误删正在写入的大文件。
                if datetime.now().timestamp()-path.stat().st_mtime > 180:
                    path.unlink(missing_ok=True)

    def start(self):
        self.maintenance = asyncio.create_task(self._maintain())

    async def _maintain(self):
        """每 30 秒巡检一次；单次失败只记日志，不让维护任务退出。"""

        while True:
            try:
                await self.recover()
            except (AppError,OSError,RetrievalUnavailable) as exc:
                logger.warning('knowledge recovery unavailable; category=%s',type(exc).__name__)
            await asyncio.sleep(30)

    async def aclose(self):
        """取消所有后台任务并关闭向量客户端。"""

        tasks = list(self.jobs)
        if self.maintenance is not None:
            tasks.append(self.maintenance)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        await self.vectors.aclose()
