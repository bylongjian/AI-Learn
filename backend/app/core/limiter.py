"""单进程滑动窗口限流器。

按客户端 IP 记录最近 window_seconds 内的请求时间戳，
超过 limit 就拒绝。只在当前进程内有效；多实例部署时应换成共享存储。
"""

from collections import deque
from time import monotonic


class RateLimiter:
    """固定窗口内的简单滑动限流；deque 头部始终是最早的请求时间。"""

    def __init__(self, limit: int, window_seconds: float, max_clients: int):
        self.limit, self.window_seconds, self.max_clients = limit, window_seconds, max_clients
        self.clients: dict[str, deque[float]] = {}

    def allow(self, ip: str, now: float | None = None) -> bool:
        """判断该 IP 本次请求是否放行；放行时会记录时间戳。"""

        now = monotonic() if now is None else now
        cutoff = now - self.window_seconds
        # 每次请求顺手清理所有过期记录，防止长期运行后字典无限增长。
        for key, timestamps in list(self.clients.items()):
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if not timestamps:
                del self.clients[key]
        if ip not in self.clients:
            # 客户端数量也有上限，避免被大量伪造 IP 拖垮内存。
            if len(self.clients) >= self.max_clients:
                return False
            self.clients[ip] = deque()
        timestamps = self.clients[ip]
        if len(timestamps) >= self.limit:
            return False
        timestamps.append(now)
        return True
