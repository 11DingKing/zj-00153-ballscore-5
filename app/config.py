from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./ballscore.db"
    API_V1_PREFIX: str = "/api/v1"
    PROJECT_NAME: str = "健身球操比赛评分系统"
    APPEAL_WINDOW_HOURS: int = 24

    class Config:
        env_file = ".env"


settings = Settings()
