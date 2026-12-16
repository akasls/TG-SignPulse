import bcrypt

MAX_BCRYPT_PASSWORD_BYTES = 72


def hash_password(password: str) -> str:
    """哈希密码"""
    pwd_bytes = password.encode("utf-8")
    if len(pwd_bytes) > MAX_BCRYPT_PASSWORD_BYTES:
        raise ValueError(f"密码长度不能超过 {MAX_BCRYPT_PASSWORD_BYTES} 字节")
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pwd_bytes, salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """验证密码"""
    try:
        pwd_bytes = plain_password.encode("utf-8")
        if len(pwd_bytes) > MAX_BCRYPT_PASSWORD_BYTES:
            return False
        return bcrypt.checkpw(pwd_bytes, hashed_password.encode("utf-8"))
    except Exception:
        return False
