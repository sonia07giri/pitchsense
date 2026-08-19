"""S3/Supabase storage for raw session audio+video archives. TODO: fill in credentials + bucket logic."""
import boto3
from app.config import settings

_s3 = boto3.client(
    "s3",
    aws_access_key_id=settings.s3_access_key,
    aws_secret_access_key=settings.s3_secret_key,
)


def upload_session_media(session_id: str, file_path: str, content_type: str) -> str:
    key = f"sessions/{session_id}/raw_media"
    # TODO: _s3.upload_file(file_path, settings.s3_bucket, key, ExtraArgs={"ContentType": content_type})
    return f"s3://{settings.s3_bucket}/{key}"
