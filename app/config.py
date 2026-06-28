from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: str = Field(alias="BOT_TOKEN")
    admin_user_ids: str = Field(default="", alias="ADMIN_USER_IDS")

    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/ai_tg_bot",
        alias="DATABASE_URL",
    )

    tgdata_api_key: str | None = Field(default=None, alias="TGDATA_API_KEY")
    tgdata_api_base: str = Field(default="https://tgdata-io.p.rapidapi.com", alias="TGDATA_API_BASE")
    tgdata_rapidapi_host: str = Field(default="tgdata-io.p.rapidapi.com", alias="TGDATA_RAPIDAPI_HOST")

    deepseek_api_key: str | None = Field(default=None, alias="DEEPSEEK_API_KEY")
    deepseek_model: str = Field(default="deepseek-v4-flash", alias="DEEPSEEK_MODEL")
    anthropic_api_key: str | None = Field(default=None, alias="ANTHROPIC_API_KEY")

    text_provider: str = Field(default="anthropic", alias="TEXT_PROVIDER")
    text_model_anthropic: str = Field(default="claude-sonnet-4-6", alias="TEXT_MODEL_ANTHROPIC")
    text_model_openai: str = Field(default="gpt-5.4-nano", alias="TEXT_MODEL_OPENAI")

    image_model: str = Field(default="gpt-image-2", alias="IMAGE_MODEL")

    mini_app_url: str = Field(default="", alias="MINI_APP_URL")
    api_public_url: str = Field(default="", alias="API_PUBLIC_URL")
    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8080, alias="API_PORT")
    cors_origins: str = Field(
        default="http://localhost:5173,https://localhost:5173",
        alias="CORS_ORIGINS",
    )

    # Бесплатный тариф (когда подписка включена)
    free_tier_text_posts: int = Field(default=5, alias="FREE_TIER_TEXT_POSTS")
    free_tier_image_posts: int = Field(default=3, alias="FREE_TIER_IMAGE_POSTS")
    # true только для dev/раннего MVP — обходит лимиты
    free_trial_unlimited: bool = Field(default=True, alias="FREE_TRIAL_UNLIMITED")

    tribute_api_key: str | None = Field(default=None, alias="TRIBUTE_API_KEY")
    cryptobot_api_token: str | None = Field(default=None, alias="CRYPTOBOT_API_TOKEN")

    support_username: str = Field(default="", alias="SUPPORT_USERNAME")

    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    embedding_model: str = Field(
        default="paraphrase-multilingual-MiniLM-L12-v2",
        alias="EMBEDDING_MODEL",
    )
    embedding_similarity_threshold: float = Field(default=0.82, alias="EMBEDDING_SIMILARITY_THRESHOLD")

    @property
    def support_contact(self) -> str:
        handle = self.support_username.strip().lstrip("@")
        return f"@{handle}" if handle else ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def admin_ids(self) -> set[int]:
        if not self.admin_user_ids.strip():
            return set()
        return {int(x.strip()) for x in self.admin_user_ids.split(",") if x.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
