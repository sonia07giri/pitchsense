from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://poc:poc@localhost:5432/poc"
    redis_url: str = "redis://localhost:6379/0"
    deepgram_api_key: str = ""
    openai_api_key: str = ""
    s3_bucket: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""

    # tunables for the real-time pipeline
    accuracy_check_interval_seconds: int = 20   # how often the LLM accuracy pass runs
    video_frame_sample_hz: float = 2.0          # facial analysis: frames per second sampled
    enable_facial_analysis: bool = False        # set true after adding models/face_landmarker.task
    facial_model_path: str = "models/face_landmarker.task"

    class Config:
        env_file = ".env"

settings = Settings()
