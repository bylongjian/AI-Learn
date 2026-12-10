"""模型基类与通用文本类型。

StrictModel 默认禁止未声明字段、禁止类型强转；
AI 输出和 HTTP 输入都用它，避免“多出来的字段被悄悄忽略”。
"""

from typing import Annotated
from pydantic import BaseModel, ConfigDict, StringConstraints

# 统一的文本约束：自动去首尾空白，禁止空串，长度上限 4000。
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class StrictModel(BaseModel):
    """严格模型：extra=forbid 拒绝未知字段，strict=True 拒绝隐式类型转换。"""

    model_config = ConfigDict(strict=True, extra="forbid")
