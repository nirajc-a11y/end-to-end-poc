from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    plivo_auth_id: str
    plivo_auth_token: str

    livekit_url: str
    livekit_api_key: str
    livekit_api_secret: str

    database_url: str
    redis_url: str

    host: str = "0.0.0.0"
    port: int = 8000
    public_url: str = "http://localhost:8000"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


settings = Settings()
