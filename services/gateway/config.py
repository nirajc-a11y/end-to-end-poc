from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    plivo_auth_id: str
    plivo_auth_token: str

    livekit_url: str
    livekit_api_key: str
    livekit_api_secret: str

    database_url: str
    redis_url: str

    deepgram_api_key: str
    groq_api_key: str
    ai_system_prompt: str = "You are a helpful AI assistant on a phone call. Be concise — phone callers don't want long answers. Keep responses under 2 sentences unless asked for more detail."
    groq_model: str = "meta-llama/llama-4-scout-17b-16e-instruct"
    groq_max_tokens: int = 256

    host: str = "0.0.0.0"
    port: int = 8000
    public_url: str = "http://localhost:8000"


settings = Settings()
