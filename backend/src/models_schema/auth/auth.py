from datetime import datetime

from pydantic import BaseModel


class Token(BaseModel):
    access_token: str
    token_type: str


class TokenData(BaseModel):
    sub: int
    ver: int = 0  # tokens from before versioning count as version 0
    iat: datetime
    exp: datetime
