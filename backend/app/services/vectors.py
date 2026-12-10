"""云端向量化 + 本地 Chroma 存储。

文本通过百炼 Embedding 接口转成向量，按用户/向量配置分 collection 存放；
查询时用 user_id + doc_id 过滤，确保只能搜到自己的文档。
Chroma 是本地嵌入式数据库，原生调用是同步的，因此统一放到线程里执行。
"""

import asyncio
from hashlib import sha256
import json
import threading

import chromadb
from chromadb.config import Settings as ChromaSettings
from chromadb.errors import ChromaError
import httpx
from pydantic import BaseModel, FiniteFloat, ValidationError

from app.services.document_parser import DocumentChunk


class RetrievalUnavailable(Exception):
    """已知的检索/向量化失败；上层可以据此降级到联网或模型兜底。"""


class EmbeddingItem(BaseModel):
    index: int
    embedding: list[FiniteFloat]


class EmbeddingResponse(BaseModel):
    data: list[EmbeddingItem]


class VectorStore:
    """管理 Embedding 请求与本地向量集合。"""

    def __init__(self, settings, *, client=None):
        self.settings = settings
        self.http = client or httpx.AsyncClient(timeout=10, trust_env=False)
        self.owns_client = client is None
        # 向量配置指纹：模型/维度/地址任一变化都会让旧向量失效，
        # collection 名里带上它，避免新旧向量混用。
        self.profile = sha256(json.dumps([settings.dashscope_base_url, settings.dashscope_embedding_model,
            settings.kb_embedding_dimensions], separators=(',',':')).encode()).hexdigest()[:24]
        self._client = None
        self._client_lock = threading.Lock()

    def configured(self):
        """只有地址和 Key 都配置了才认为向量化可用。"""
        return bool(self.settings.dashscope_api_key and self.settings.dashscope_api_key.get_secret_value().strip()
                    and self.settings.dashscope_base_url)

    def _collection(self, doc):
        """按用户 + 向量配置取/建 collection；Chroma 客户端只初始化一次。"""

        # PersistentClient 是同步的，用线程锁保护首次初始化。
        with self._client_lock:
            if self._client is None:
                self._client = chromadb.PersistentClient(path=str(self.settings.chroma_persist_dir),
                    settings=ChromaSettings(anonymized_telemetry=False))
        return self._client.get_or_create_collection(name=f'kb_u_{doc.user_id}_{doc.embedding_profile}', embedding_function=None)

    async def embed(self, texts):
        """调用 Embedding 接口，并校验返回的条数、顺序和维度。"""

        if not self.configured():
            raise RetrievalUnavailable('向量化服务未配置')
        try:
            response = await self.http.post(self.settings.dashscope_base_url + '/embeddings',
                headers={'Authorization': 'Bearer ' + self.settings.dashscope_api_key.get_secret_value()},
                json={'model':self.settings.dashscope_embedding_model,'input':texts,
                      'dimensions':self.settings.kb_embedding_dimensions,'encoding_format':'float'}, timeout=10)
            response.raise_for_status()
            result = EmbeddingResponse.model_validate_json(response.content)
            items = sorted(result.data, key=lambda item:item.index)
            # 服务端可能乱序返回；按 index 排序后仍要核对是否覆盖全部输入，维度也必须一致。
            if [item.index for item in items] != list(range(len(texts))) or any(
                    len(item.embedding) != self.settings.kb_embedding_dimensions for item in items):
                raise ValueError('Embedding response dimensions or indices do not match')
            return [item.embedding for item in items]
        except (httpx.HTTPError, ValidationError, ValueError):
            raise RetrievalUnavailable('向量化服务失败，请稍后重试') from None

    def _scope(self, doc):
        """Chroma where 条件：只能访问当前用户、当前文档的片段。"""
        return {'$and':[{'user_id':{'$eq':doc.user_id}},{'doc_id':{'$eq':doc.doc_id}}]}

    async def add(self, doc, chunks):
        """分批向量化并写入 collection；写入过程不可被取消打断。"""

        if doc.embedding_profile != self.profile:
            raise RetrievalUnavailable('向量模型配置已改变，请删除文档后重新上传')
        size = self.settings.kb_embedding_batch_size
        for start in range(0,len(chunks),size):
            batch = chunks[start:start+size]
            vectors = await self.embed([chunk.text for chunk in batch])
            def write():
                self._collection(doc).add(ids=[f'{doc.doc_id}:{chunk.index}' for chunk in batch],
                    documents=[chunk.text for chunk in batch], embeddings=vectors,
                    metadatas=[{'user_id':doc.user_id,'doc_id':doc.doc_id,'file_name':doc.file_name,
                        'chunk_index':chunk.index, **({'page':chunk.page} if chunk.page is not None else {})} for chunk in batch])
            # 删除/超时可能取消等待者。用 shield 等原生写入真正结束，
            # 防止“清理先跑完、写入后落盘”留下孤儿向量。
            task = asyncio.create_task(asyncio.to_thread(write))
            cancelled = False
            try:
                while True:
                    try:
                        await asyncio.shield(task)
                        break
                    except asyncio.CancelledError:
                        # 删除、截止时间和服务关闭都可能取消等待者。
                        cancelled = True
            except (ChromaError, OSError):
                raise RetrievalUnavailable('本地向量保存失败，请稍后重试') from None
            if cancelled:
                raise asyncio.CancelledError()

    async def search(self, doc, query):
        """在指定文档范围内做相似度检索，返回带页码的片段。"""
        if doc.embedding_profile != self.profile:
            raise RetrievalUnavailable('向量模型配置已改变，请删除文档后重新上传')
        vectors = await self.embed([query])
        def read():
            result = self._collection(doc).query(query_embeddings=vectors, where=self._scope(doc),
                n_results=self.settings.kb_retrieve_top_k, include=['documents','metadatas'])
            return [DocumentChunk(text,meta['chunk_index'],meta.get('page'))
                for text,meta in zip(result['documents'][0],result['metadatas'][0])]
        try:
            return await asyncio.to_thread(read)
        except (ChromaError, OSError):
            raise RetrievalUnavailable('本地文档检索失败') from None

    async def delete(self, doc):
        """删除该文档的全部向量；失败时抛可降级异常。"""
        def remove():
            self._collection(doc).delete(where=self._scope(doc))
        try:
            await asyncio.to_thread(remove)
        except (ChromaError, OSError):
            raise RetrievalUnavailable('本地文档清理失败') from None

    async def aclose(self):
        """只关闭自己创建的 HTTP 客户端。"""
        if self.owns_client:
            await self.http.aclose()
