"""私有知识库路由。

上传返回 202：文件已接收并开始后台处理，前端轮询列表获取就绪状态；
删除同样返回 202，清理在后台完成。
"""

from fastapi import APIRouter, Depends, Form, Request, UploadFile

from app.core.identity import Identity
from app.routes.user import required_identity, success

router = APIRouter(prefix='/api/v1/knowledge')


@router.post('/documents',status_code=202)
async def upload_document(file: UploadFile, request: Request, identity: Identity=Depends(required_identity),
                          file_name: str | None=Form(default=None,max_length=255)):
    """上传文档（202）；可选 file_name 用于覆盖客户端文件名。"""

    if file_name is not None:
        file.filename = file_name
    doc = await request.app.state.documents.upload(identity.user_id,file)
    return success(doc.model_dump(mode='json'))


@router.get('/documents')
async def list_documents(request: Request,identity: Identity=Depends(required_identity)):
    """列出当前用户的文档，并附带配额与单文件大小上限。"""
    service = request.app.state.documents
    docs = await service.repository.list(identity.user_id)
    return success({'items':[doc.model_dump(mode='json') for doc in docs],
        'limit':service.settings.kb_max_documents_per_user,'max_file_bytes':service.settings.kb_max_file_size_mb*1024*1024})


@router.get('/documents/{doc_id}')
async def document_status(doc_id: str, request: Request,identity: Identity=Depends(required_identity)):
    """查询单份文档的处理状态（前端轮询用）。"""
    doc = await request.app.state.documents.repository.get(identity.user_id,doc_id)
    return success(doc.model_dump(mode='json'))


@router.delete('/documents/{doc_id}',status_code=202)
async def delete_document(doc_id: str,request: Request,identity: Identity=Depends(required_identity)):
    """标记删除（202），实际清理在后台进行。"""
    await request.app.state.documents.delete(identity.user_id,doc_id)
    return success({'doc_id':doc_id,'status':'deleting'})
