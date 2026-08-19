"""arq worker — end-of-session report generation, runs off the critical path."""
from arq.connections import RedisSettings
from app.config import settings
from app.services.llm_eval import generate_report


async def generate_session_report(ctx, session_id: str):
    # TODO: pull all events for session_id from Postgres, call generate_report(),
    # persist result, optionally archive raw media via storage.object_store
    pass


class WorkerSettings:
    functions = [generate_session_report]
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
