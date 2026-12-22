import bcrypt

MAX_BCRYPT_PASSWORD_BYTES = 72


def hash_password(password: str) -> str:
    """哈希密码"""
    if not isinstance(password, str):
        raise ValueError("密码必须为字符串")
    pwd_bytes = password.encode("utf-8")
    if len(pwd_bytes) > MAX_BCRYPT_PASSWORD_BYTES:
        raise ValueError(f"密码长度不能超过 {MAX_BCRYPT_PASSWORD_BYTES} 字节")
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pwd_bytes, salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """验证密码（使用 bcrypt.checkpw 常量时间比较）"""
    if not isinstance(plain_password, str) or not isinstance(hashed_password, str):
        return False
    if not hashed_password:
        return False
    try:
        pwd_bytes = plain_password.encode("utf-8")
        if len(pwd_bytes) > MAX_BCRYPT_PASSWORD_BYTES:
            return False
        return bcrypt.checkpw(pwd_bytes, hashed_password.encode("utf-8"))
    except Exception:
        return False
