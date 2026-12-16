from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://postgres:password@db:5432/preuw_db"
    redis_url: str = "redis://redis:6379/0"
    mcp_rules_url: str = "http://mcp-rules:8001"
    mock_los_url: str = "http://mock-los:8002"
    webhook_hmac_secret: str = "dev_hmac_secret_change_me"
    mcp_capability_secret: str = "dev_mcp_token_secret_change_me"
    llm_provider: str = "gemini"
    llm_api_key: str = ""
    llm_fast_model_snapshot: str = "gemini-3.5-flash-lite"
    llm_frontier_model_snapshot: str = "gemini-3.5-flash-lite"
    los_concurrency_pool_max: int = 30
    los_concurrency_soft_cap_pct: int = 80


settings = Settings()
