"""Temporary public media hosting for Instagram's URL-based publishing.

Backends: supabase (Storage, default when SUPABASE_URL is set), cloudinary (free plan) and s3
(any S3-compatible bucket such as R2; needs the optional boto3 dependency).
Objects are short-lived: they are deleted after Instagram ingests them.
"""
from __future__ import annotations
import hashlib, os, time, uuid
from pathlib import Path
from urllib.parse import quote
import requests


def _env(name, default=''): return (os.getenv(name) or default).strip()
def content_type(path: Path): return 'video/mp4' if path.suffix.lower() == '.mp4' else 'image/jpeg'


def backend_name():
    name = _env('MEDIA_BACKEND', 'auto').lower()
    if name == 'auto':
        if _env('SUPABASE_URL') and _env('SUPABASE_SECRET_KEY'): return 'supabase'
        if _env('CLOUDINARY_CLOUD_NAME'): return 'cloudinary'
        if _env('S3_BUCKET'): return 's3'
        return 'none'
    if name not in ('supabase', 'cloudinary', 's3'): raise ValueError('MEDIA_BACKEND must be auto, supabase, cloudinary or s3')
    return name


def open_media():
    name = backend_name()
    if name == 'supabase': return SupabaseMedia(_env('SUPABASE_URL'), _env('SUPABASE_SECRET_KEY'), _env('SUPABASE_BUCKET', 'beyond-known-media'))
    if name == 'cloudinary': return CloudinaryMedia(_env('CLOUDINARY_CLOUD_NAME'), _env('CLOUDINARY_API_KEY'), _env('CLOUDINARY_API_SECRET'))
    if name == 's3': return S3Media()
    raise RuntimeError('Configure media hosting: Supabase Storage, Cloudinary or S3 (see .env.example)')


def verify_public(url):
    if not url.startswith('https://'): raise ValueError('Public media URL must be HTTPS')
    for attempt in range(3):
        r = requests.head(url, timeout=20, allow_redirects=True)
        if r.ok: return
        time.sleep(2 * (attempt + 1))
    r.raise_for_status()


class SupabaseMedia:
    name = 'supabase'

    def __init__(self, url, key, bucket):
        if not (url and key and bucket): raise RuntimeError('Set SUPABASE_URL, SUPABASE_SECRET_KEY and SUPABASE_BUCKET')
        self.base = url.rstrip('/') + '/storage/v1'; self.bucket = bucket
        self.headers = {'apikey': key, 'Authorization': 'Bearer ' + key}

    def upload(self, path: Path, key: str):
        with open(path, 'rb') as f:
            r = requests.post(f'{self.base}/object/{self.bucket}/{quote(key)}', data=f, timeout=120,
                              headers={**self.headers, 'Content-Type': content_type(path), 'x-upsert': 'false', 'Cache-Control': '3600'})
        if not r.ok: raise RuntimeError(f'Supabase Storage upload failed: HTTP {r.status_code} {r.text[:200]}')
        return key, f'{self.base}/object/public/{self.bucket}/{quote(key)}'

    def delete(self, keys):
        if not keys: return
        r = requests.delete(f'{self.base}/object/{self.bucket}', json={'prefixes': list(keys)}, headers=self.headers, timeout=30)
        if not r.ok: raise RuntimeError(f'Supabase Storage delete failed: HTTP {r.status_code}')


class CloudinaryMedia:
    name = 'cloudinary'

    def __init__(self, cloud, api_key, secret):
        if not (cloud and api_key and secret): raise RuntimeError('Set CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET')
        self.cloud, self.api_key, self.secret = cloud, api_key, secret

    def _signed(self, params):
        payload = '&'.join(f'{k}={params[k]}' for k in sorted(params))
        return {**params, 'api_key': self.api_key, 'signature': hashlib.sha1((payload + self.secret).encode()).hexdigest()}

    def upload(self, path: Path, key: str):
        kind = 'video' if path.suffix.lower() == '.mp4' else 'image'
        public_id = key.rsplit('.', 1)[0]
        with open(path, 'rb') as f:
            r = requests.post(f'https://api.cloudinary.com/v1_1/{self.cloud}/{kind}/upload', files={'file': f},
                              data=self._signed({'public_id': public_id, 'timestamp': int(time.time())}), timeout=180)
        if not r.ok: raise RuntimeError(f'Cloudinary upload failed: HTTP {r.status_code}')
        return f'{kind}:{public_id}', r.json()['secure_url']

    def delete(self, keys):
        for key in keys:
            kind, public_id = key.split(':', 1)
            r = requests.post(f'https://api.cloudinary.com/v1_1/{self.cloud}/{kind}/destroy',
                              data=self._signed({'public_id': public_id, 'timestamp': int(time.time()), 'invalidate': 'true'}), timeout=30)
            if not r.ok: raise RuntimeError(f'Cloudinary delete failed: HTTP {r.status_code}')


class S3Media:
    name = 's3'

    def __init__(self):
        required = ['S3_ENDPOINT_URL', 'S3_ACCESS_KEY_ID', 'S3_SECRET_ACCESS_KEY', 'S3_BUCKET', 'S3_PUBLIC_BASE_URL']
        if any(not _env(x) for x in required): raise RuntimeError('Configure S3 object storage in .env')
        try: import boto3
        except ImportError as e: raise RuntimeError('pip install -r requirements-optional.txt for the S3 backend') from e
        self.base = _env('S3_PUBLIC_BASE_URL').rstrip('/'); self.bucket = _env('S3_BUCKET')
        self.client = boto3.client('s3', endpoint_url=_env('S3_ENDPOINT_URL'), aws_access_key_id=_env('S3_ACCESS_KEY_ID'),
                                   aws_secret_access_key=_env('S3_SECRET_ACCESS_KEY'), region_name='auto')

    def upload(self, path: Path, key: str):
        self.client.upload_file(str(path), self.bucket, key, ExtraArgs={'ContentType': content_type(path)})
        return key, self.base + '/' + quote(key)

    def delete(self, keys):
        if keys:
            result = self.client.delete_objects(Bucket=self.bucket, Delete={'Objects': [{'Key': k} for k in keys]})
            errors = result.get('Errors') or []
            if errors:
                details = ', '.join(f"{item.get('Key', '?')}: {item.get('Message', item.get('Code', 'delete failed'))}" for item in errors)
                raise RuntimeError(f'S3 failed to delete {len(errors)} object(s): {details}')


def new_key(day, path: Path): return f'beyond-known/{day}/{uuid.uuid4().hex}/{path.name}'
