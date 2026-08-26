from pydantic import field_validator
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://poc:poc@localhost:5432/poc"
    deepgram_api_key: str = ""
    openai_api_key: str = ""

    # tunables for the real-time pipeline
    accuracy_check_interval_seconds: int = 20   # how often the LLM accuracy pass runs
    video_frame_sample_hz: float = 2.0          # facial analysis: frames per second sampled
    enable_facial_analysis: bool = False        # set true after adding models/face_landmarker.task
    facial_model_path: str = "models/face_landmarker.task"

    @field_validator("database_url", mode="before")
    @classmethod
    def use_async_postgres_driver(cls, value: str) -> str:
        """Hosted providers supply a standard Postgres URL; SQLAlchemy needs asyncpg."""
        if isinstance(value, str) and value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+asyncpg://", 1)
        if isinstance(value, str) and value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql+asyncpg://", 1)
        return value

    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()
