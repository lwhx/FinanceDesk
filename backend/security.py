"""密码哈希、会话令牌哈希与按来源分桶的滑动窗口限流器。"""
import hashlib
import hmac
import secrets
import time
from collections import deque
from threading import Lock


def password_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt:{salt.hex()}:{derived.hex()}"


def verify_password(password, encoded):
    try:
        algorithm, salt, _ = encoded.split(":")
        if algorithm != "scrypt":
            return False
        return hmac.compare_digest(password_hash(password, bytes.fromhex(salt)), encoded)
    except (ValueError, TypeError):
        return False


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class LoginLimiter:
    """按来源键隔离的 10 分钟滑动窗口限流器，防止单一来源触发全局拒绝服务。"""

    def __init__(self, limit: int = 10, window_seconds: int = 600, max_keys: int = 1024):
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._buckets: dict[str, deque[float]] = {}
        self.lock = Lock()

    def allow(self, key: str = "global") -> bool:
        bucket_key = (key or "global")[:128]
        with self.lock:
            now = time.monotonic()
            cutoff = now - self.window_seconds
            bucket = self._buckets.get(bucket_key)
            if bucket is None:
                if len(self._buckets) >= self.max_keys:
                    # 淘汰已过期空桶；若仍满则淘汰最早活跃键
                    stale = [k for k, q in self._buckets.items() if not q or q[-1] < cutoff]
                    for k in stale:
                        del self._buckets[k]
                    if len(self._buckets) >= self.max_keys:
                        oldest = min(self._buckets, key=lambda k: self._buckets[k][-1])
                        del self._buckets[oldest]
                bucket = deque()
                self._buckets[bucket_key] = bucket
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            return True
