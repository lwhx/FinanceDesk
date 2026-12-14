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
    def __init__(self):
        self.attempts = deque()
        self.lock = Lock()

    def allow(self):
        with self.lock:
            t = time.monotonic()
            while self.attempts and self.attempts[0] < t - 600:
                self.attempts.popleft()
            if len(self.attempts) >= 10:
                return False
            self.attempts.append(t)
            return True
