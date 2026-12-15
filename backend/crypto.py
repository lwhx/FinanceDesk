"""配置中心敏感字段加密模块（HKDF-SHA256 + AES-256-GCM + AAD）。"""
import base64
import binascii
import hashlib
import hmac
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ENC_PREFIX = "enc:v1:"
NONCE_SIZE = 12
TAG_SIZE = 16
KEY_SIZE = 32
CONFIG_INFO = b"financedesk-config-v1"
SETUP_INFO = b"financedesk-setup-code-v1"


class CryptoError(Exception):
    """仅暴露稳定的非敏感错误码，不携带密钥或密文内容。"""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def generate_master_key() -> str:
    """生成 32 字节 Base64URL 主密钥。"""
    return base64.urlsafe_b64encode(secrets.token_bytes(KEY_SIZE)).decode("ascii")


def parse_master_key(raw: str) -> bytes:
    """校验并解码 Base64URL 编码的 32 字节主密钥。"""
    if not isinstance(raw, str):
        raise CryptoError("invalid_master_key")
    text = raw.strip()
    if not text:
        raise CryptoError("missing_master_key")
    # 允许省略或携带 '=' 填充，但严格校验字符集与解码长度
    padded = text + "=" * (-len(text) % 4)
    try:
        key = base64.b64decode(padded, altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        raise CryptoError("invalid_master_key") from None
    if len(key) != KEY_SIZE:
        raise CryptoError("invalid_master_key")
    return key


def master_key_from_env(env=None) -> bytes:
    """从环境变量 FINANCEDESK_MASTER_KEY 读取并解析主密钥。"""
    source = os.environ if env is None else env
    return parse_master_key(source.get("FINANCEDESK_MASTER_KEY", ""))


class ConfigCrypto:
    """使用主密钥派生的子密钥对单条配置执行带 AAD 绑定的认证加密。"""

    def __init__(self, master_key: bytes):
        if not isinstance(master_key, (bytes, bytearray)) or len(master_key) != KEY_SIZE:
            raise CryptoError("invalid_master_key")
        dek = HKDF(
            algorithm=hashes.SHA256(),
            length=KEY_SIZE,
            salt=None,
            info=CONFIG_INFO,
        ).derive(bytes(master_key))
        self._aead = AESGCM(dek)
        self._setup_key = HKDF(
            algorithm=hashes.SHA256(),
            length=KEY_SIZE,
            salt=None,
            info=SETUP_INFO,
        ).derive(bytes(master_key))

    def derive_setup_code(self, nonce: str) -> str:
        """基于独立子密钥与安装 nonce 派生 32 位一次性初始化授权码。"""
        return hmac.new(self._setup_key, ("setup/v1/" + nonce).encode("utf-8"), hashlib.sha256).hexdigest()[:32]

    @classmethod
    def from_raw(cls, raw: str) -> "ConfigCrypto":
        return cls(parse_master_key(raw))

    @staticmethod
    def _aad(key_name: str) -> bytes:
        return f"app_settings:{key_name}:v1".encode("utf-8")

    @staticmethod
    def is_encrypted(value: str) -> bool:
        return isinstance(value, str) and value.startswith(ENC_PREFIX)

    def encrypt(self, key_name: str, plaintext: str) -> str:
        """加密明文字符串，绑定配置键作为 AAD 防止密文跨键替换。"""
        if not isinstance(key_name, str) or not key_name:
            raise CryptoError("invalid_key_name")
        if not isinstance(plaintext, str):
            raise CryptoError("invalid_plaintext")
        nonce = secrets.token_bytes(NONCE_SIZE)
        ct = self._aead.encrypt(nonce, plaintext.encode("utf-8"), self._aad(key_name))
        encoded = base64.urlsafe_b64encode(nonce + ct).decode("ascii")
        return ENC_PREFIX + encoded

    def decrypt(self, key_name: str, token: str) -> str:
        """解密并验证认证标签与 AAD 绑定。"""
        if not isinstance(token, str) or not token.startswith(ENC_PREFIX):
            raise CryptoError("invalid_ciphertext")
        payload = token[len(ENC_PREFIX):]
        padded = payload + "=" * (-len(payload) % 4)
        try:
            raw = base64.b64decode(padded, altchars=b"-_", validate=True)
        except (ValueError, binascii.Error):
            raise CryptoError("invalid_ciphertext") from None
        if len(raw) < NONCE_SIZE + TAG_SIZE:
            raise CryptoError("invalid_ciphertext")
        nonce, ct = raw[:NONCE_SIZE], raw[NONCE_SIZE:]
        try:
            plain = self._aead.decrypt(nonce, ct, self._aad(key_name))
            return plain.decode("utf-8")
        except (InvalidTag, UnicodeDecodeError):
            raise CryptoError("decrypt_failed") from None
