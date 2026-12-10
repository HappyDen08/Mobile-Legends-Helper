from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    bot_token: str
    postgres_user: str = "mlbb_user"
    postgres_password: str = "mlbb_password"
    postgres_db: str = "mlbb_bot"
    postgres_host: str = "db"
    postgres_port: int = 5432
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    openai_api_key: str = ""
    openai_model: str = "gpt-4o"
    throttle_rate_limit: float = 0.5
    throttle_max_messages: int = 10
    throttle_window: float = 60.0
    openai_max_concurrent: int = 5
    # The admin panel is mounted only when all three are set.
    admin_username: str = ""
    admin_password: str = ""
    admin_secret_key: str = ""

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    class Config:
        env_file = ".env"


settings = Settings()
