#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Upload a local file to RSS/OSS and return a public URL.

This mirrors the Java flow:
1) POST /external/signature/getSignature  -> SignatureDTO
2) Upload file using fields in SignatureDTO
3) Return signature.publicRelativeUrl
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import pathlib
import sys
from typing import Any, Dict, Optional

import requests

DEFAULT_RSS_BASE_URL = "https://rpc-daily.palmmerchant.com/merchant-rss"
DEFAULT_TYPE_CODE = "UPLOAD_CHANNEL_FILE"


def _headers_from_env() -> Dict[str, str]:
    headers: Dict[str, str] = {"Content-Type": "application/json"}

    country_code = os.getenv("COUNTRY_CODE")
    if country_code:
        headers.setdefault("countryCode", country_code)
        headers.setdefault("Country-Code", country_code)
        headers.setdefault("X-Country-Code", country_code)

    tnt_code = os.getenv("TNT_CODE")
    if tnt_code:
        headers.setdefault("tntCode", tnt_code)
        headers.setdefault("Tnt-Code", tnt_code)
        headers.setdefault("X-Tnt-Code", tnt_code)

    return headers


def get_signature(*, rss_base_url: str, resource_name: str, type_code: str, timeout_s: float) -> Dict[str, Any]:
    url = rss_base_url.rstrip("/") + "/external/signature/getSignature"
    payload = {"resourceName": resource_name, "typeCode": type_code}
    resp = requests.post(url, headers=_headers_from_env(), data=json.dumps(payload), timeout=timeout_s)
    resp.raise_for_status()
    return resp.json()


def _pick(d: Dict[str, Any], *keys: str) -> Optional[Any]:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _upload_by_presigned_put(*, put_url: str, file_path: pathlib.Path, content_type: str, timeout_s: float,
                             extra_headers: Optional[Dict[str, str]] = None) -> requests.Response:
    headers = {"Content-Type": content_type}
    if extra_headers:
        headers.update(extra_headers)
    with file_path.open("rb") as f:
        r = requests.put(put_url, data=f, headers=headers, timeout=timeout_s)
    r.raise_for_status()
    return r


def _upload_by_multipart_form(*, post_url: str, form_fields: Dict[str, Any], file_field_name: str,
                              file_path: pathlib.Path, file_name: str, content_type: str,
                              timeout_s: float) -> requests.Response:
    with file_path.open("rb") as f:
        files = {file_field_name: (file_name, f, content_type)}
        r = requests.post(post_url, data=form_fields, files=files, timeout=timeout_s)
    r.raise_for_status()
    return r


def upload_with_signature(*, signature: Dict[str, Any], file_path: pathlib.Path, timeout_s: float) -> Dict[str, Any]:
    public_url = _pick(signature, "publicRelativeUrl", "publicUrl", "url")
    if not public_url:
        raise RuntimeError(f"signature missing publicRelativeUrl. signature keys={list(signature.keys())}")

    file_name = file_path.name
    content_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"

    put_url = _pick(signature, "putUrl", "uploadUrl", "presignedUrl", "signedUrl")
    put_method = str(_pick(signature, "method", "httpMethod") or "").upper()
    if put_url and (put_method in ("PUT", "") or "?" in str(put_url)):
        extra_headers = _pick(signature, "headers", "uploadHeaders")
        resp = _upload_by_presigned_put(
            put_url=str(put_url),
            file_path=file_path,
            content_type=content_type,
            timeout_s=timeout_s,
            extra_headers=extra_headers if isinstance(extra_headers, dict) else None,
        )
        return {
            "uploadMode": "presigned_put",
            "publicUrl": str(public_url),
            "uploadStatusCode": resp.status_code,
            "uploadResponseHeaders": dict(resp.headers),
            "uploadResponseBody": resp.text,
        }

    post_url = _pick(signature, "host", "postUrl", "uploadHost", "endpoint")
    if not post_url:
        raise RuntimeError(
            "signature missing upload host/url fields. "
            f"signature keys={list(signature.keys())}, publicRelativeUrl={public_url}"
        )

    form: Dict[str, Any] = {}
    nested_form = _pick(signature, "form", "fields", "postFields", "data")
    if isinstance(nested_form, dict):
        form.update(nested_form)

    key = _pick(signature, "objectKey", "key")
    if key and "key" not in form:
        form["key"] = key
    policy = _pick(signature, "policy")
    if policy and "policy" not in form:
        form["policy"] = policy
    access_id = _pick(signature, "accessId", "OSSAccessKeyId", "accessKeyId")
    if access_id and "OSSAccessKeyId" not in form and "accessId" not in form:
        form["OSSAccessKeyId"] = access_id
    sig = _pick(signature, "signature")
    if sig and "signature" not in form:
        form["signature"] = sig
    callback = _pick(signature, "callback")
    if callback and "callback" not in form:
        form["callback"] = callback
    security_token = _pick(signature, "securityToken", "x-oss-security-token", "stsToken")
    if security_token and "x-oss-security-token" not in form:
        form["x-oss-security-token"] = security_token

    file_field_name = str(_pick(signature, "fileFieldName") or "file")

    resp = _upload_by_multipart_form(
        post_url=str(post_url),
        form_fields=form,
        file_field_name=file_field_name,
        file_path=file_path,
        file_name=file_name,
        content_type=content_type,
        timeout_s=timeout_s,
    )
    return {
        "uploadMode": "multipart_form",
        "publicUrl": str(public_url),
        "uploadStatusCode": resp.status_code,
        "uploadResponseHeaders": dict(resp.headers),
        "uploadResponseBody": resp.text,
    }


def upload_file(file: str | os.PathLike[str], *, rss_base_url: str = DEFAULT_RSS_BASE_URL,
                type_code: str = DEFAULT_TYPE_CODE, timeout_s: float = 900.0) -> Dict[str, Any]:
    file_path = pathlib.Path(file).expanduser().resolve()
    if not file_path.exists() or not file_path.is_file():
        raise FileNotFoundError(f"file not found: {file_path}")

    signature = get_signature(
        rss_base_url=rss_base_url,
        resource_name=file_path.name,
        type_code=type_code,
        timeout_s=timeout_s,
    )
    upload_result = upload_with_signature(signature=signature, file_path=file_path, timeout_s=timeout_s)
    return {
        "file": str(file_path),
        "rssBaseUrl": rss_base_url,
        "typeCode": type_code,
        "signature": signature,
        "result": upload_result,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Upload a local file to RSS/OSS and print full result JSON.")
    parser.add_argument("file", help="Local file path")
    parser.add_argument("--rss-base-url", default=os.getenv("RSS_BASE_URL", DEFAULT_RSS_BASE_URL))
    parser.add_argument("--type-code", default=os.getenv("RSS_TYPE_CODE", DEFAULT_TYPE_CODE))
    parser.add_argument("--timeout-s", type=float, default=float(os.getenv("TIMEOUT_S", "10")))
    args = parser.parse_args(argv)

    try:
        result = upload_file(
            args.file,
            rss_base_url=args.rss_base_url,
            type_code=args.type_code,
            timeout_s=args.timeout_s,
        )
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 2

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
