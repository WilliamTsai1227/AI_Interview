"""S3 相容物件儲存：預簽名上傳／下載、HEAD 驗證、讀取、刪除。

boto3 是同步函式庫，網路呼叫一律丟到 thread（anyio.to_thread）。
預簽名網址用 s3_public_endpoint（瀏覽器看得到的位址）簽發。
"""
import anyio
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import settings

_cfg = Config(signature_version="s3v4", s3={"addressing_style": "path"})


def _make(endpoint: str):
    # 金鑰留空時交給 boto3 自己找憑證（EC2 執行角色、AWS_PROFILE 等），正式環境可以不放長期金鑰
    return boto3.client("s3", endpoint_url=endpoint, region_name=settings.s3_region,
                        aws_access_key_id=settings.s3_access_key or None,
                        aws_secret_access_key=settings.s3_secret_key or None,
                        config=_cfg)


_s3 = _make(settings.s3_endpoint)
_s3_public = _make(settings.s3_public_endpoint or settings.s3_endpoint)
B = settings.s3_bucket


def presign_put(key: str, content_type: str, size: int, expires: int = 300) -> str:
    """Content-Length 也簽進網址：S3 只收大小跟申請時完全一樣的檔案，超過上限的檔案在寫入前就被拒絕。"""
    return _s3_public.generate_presigned_url(
        "put_object", Params={"Bucket": B, "Key": key, "ContentType": content_type, "ContentLength": size}, ExpiresIn=expires)


def presign_get(key: str, expires: int = 300, content_type: str | None = None) -> str:
    params = {"Bucket": B, "Key": key}
    if content_type:
        params["ResponseContentType"] = content_type
    return _s3_public.generate_presigned_url("get_object", Params=params, ExpiresIn=expires)


async def head(key: str) -> dict | None:
    def _h():
        try:
            return _s3.head_object(Bucket=B, Key=key)
        except ClientError:
            return None
    return await anyio.to_thread.run_sync(_h)


async def read(key: str, byte_range: str | None = None) -> bytes:
    def _r():
        kw = {"Bucket": B, "Key": key}
        if byte_range:
            kw["Range"] = byte_range
        return _s3.get_object(**kw)["Body"].read()
    return await anyio.to_thread.run_sync(_r)


async def put(key: str, data: bytes, content_type: str) -> None:
    await anyio.to_thread.run_sync(lambda: _s3.put_object(Bucket=B, Key=key, Body=data, ContentType=content_type))


async def copy(src: str, dst: str) -> None:
    await anyio.to_thread.run_sync(lambda: _s3.copy_object(Bucket=B, Key=dst, CopySource={"Bucket": B, "Key": src}))


async def delete(*keys: str) -> dict[str, str]:
    """一次刪最多 1000 個物件；回傳刪失敗的 {key: 原因}（不存在的物件算刪成功）。整批呼叫失敗時直接丟例外。

    要確定檔案真的刪掉，請用 app.core.purge，不要直接呼叫這裡。
    """
    keys = tuple(dict.fromkeys(k for k in keys if k))
    if not keys:
        return {}
    r = await anyio.to_thread.run_sync(
        lambda: _s3.delete_objects(Bucket=B, Delete={"Objects": [{"Key": k} for k in keys], "Quiet": True}))
    return {e.get("Key", ""): f"{e.get('Code', '')}: {e.get('Message', '')}"[:300] for e in r.get("Errors") or []}


async def ensure_bucket() -> None:
    def _e():
        try:
            _s3.head_bucket(Bucket=B)
        except ClientError:
            # AWS S3 在 us-east-1 以外要指定 region，否則 create_bucket 會失敗；MinIO 不在意
            kw = {}
            if settings.s3_region and settings.s3_region != "us-east-1":
                kw["CreateBucketConfiguration"] = {"LocationConstraint": settings.s3_region}
            _s3.create_bucket(Bucket=B, **kw)
        # 允許瀏覽器直接 PUT／GET（預簽名網址）
        try:
            _s3.put_bucket_cors(Bucket=B, CORSConfiguration={"CORSRules": [{
                "AllowedOrigins": [settings.base_url, "http://localhost:8009", "http://127.0.0.1:8009"],
                "AllowedMethods": ["PUT", "GET", "HEAD"], "AllowedHeaders": ["*"], "MaxAgeSeconds": 3000}]})
        except ClientError:
            pass  # MinIO 預設允許所有來源
    await anyio.to_thread.run_sync(_e)
