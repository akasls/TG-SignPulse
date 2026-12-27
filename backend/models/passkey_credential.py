from __future__ import annotations

from sqlalchemy import Column, DateTime, Integer, String, Text

from backend.core.database import Base
from backend.utils.time import utc_now_naive


class PasskeyCredential(Base):
    __tablename__ = "passkey_credentials"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    credential_id = Column(String(512), unique=True, nullable=False, index=True)
    public_key_pem = Column(Text, nullable=False)
    alg = Column(Integer, nullable=False)  # -7 ES256, -257 RS256, -8 EdDSA
    sign_count = Column(Integer, default=0, nullable=False)
    name = Column(String(80), nullable=False)
    device_name = Column(String(80), nullable=False)
    transports = Column(String(128), default="", nullable=False)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    last_used_at = Column(DateTime, nullable=True)
