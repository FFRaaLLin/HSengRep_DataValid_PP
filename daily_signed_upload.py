#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import pathlib
import time
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import requests


SIGNATURE_URL = "https://manage-gw-daily.palmpay-inc.com/api/merchant-rss/public/signature/getSignature"
REAL_REFERER = "https://admin-daily.palmmerchant.com/cornucopia/#/finance/file-center/file-upload"
REFERER = "https://admin-daily.palmmerchant.com/"
ORIGIN = "https://admin-daily.palmmerchant.com"


def compact_json(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def build_admin_sign(sign_params: Dict[str, Any]) -> str:
    timestamp = str(sign_params["timestamp"])
    sign_str = "".join(
        f"{key}{compact_json(sign_params[key])}"
        for key in sorted(sign_params)
    )
    digest = hmac.new(timestamp.encode("utf-8"), sign_str.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("utf-8")


def build_signed_headers(
    *,
    payload: Dict[str, Any],
    token: str,
    device_id: str,
    timestamp: Optional[str] = None,
    sign: Optional[str] = None,
) -> Dict[str, str]:
    timestamp = timestamp or str(int(time.time() * 1000))
    sign_params = {
        "typeCode": payload["typeCode"],
        "resourceName": payload["resourceName"],
        "token": token,
        "timestamp": timestamp,
        "device-id": device_id,
        "app-code": "cornucopia",
        "device-type": "WEB",
        "lang": "en_US",
        "country-code": "NG",
        "real-referer": REAL_REFERER,
    }
    sign = sign or build_admin_sign(sign_params)

    return {
        "accept": "application/json",
        "accept-language": "en-US,en;q=0.9,zh-CN;q=0.8,zh;q=0.7",
        "app-code": "cornucopia",
        "content-type": "application/json;charset=UTF-8",
        "country-code": "NG",
        "countrycode": "NG",
        "device-id": device_id,
        "device-type": "WEB",
        "lang": "en_US",
        "origin": ORIGIN,
        "priority": "u=1, i",
        "real-referer": REAL_REFERER,
        "referer": REFERER,
        "sec-ch-ua": '"Google Chrome";v="147", "Not.A/Brand";v="8", "Chromium";v="147"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "cross-site",
        "sign": sign,
        "timestamp": timestamp,
        "tntcode": "palmpay",
        "token": token,
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/147.0.0.0 Safari/537.36"
        ),
    }


def unwrap_data(body: Any) -> Dict[str, Any]:
    if not isinstance(body, dict):
        raise RuntimeError(f"expected json object, got {type(body).__name__}: {body!r}")
    if body.get("success") is False or body.get("status") is False:
        raise RuntimeError(f"gateway returned failure: {json.dumps(body, ensure_ascii=False)}")
    data = body.get("data")
    if isinstance(data, dict):
        return data
    return body


def pick(d: Dict[str, Any], *keys: str) -> Optional[Any]:
    for key in keys:
        if key in d and d[key] not in (None, ""):
            return d[key]
    return None


def get_signature(
    *,
    file_name: str,
    token: str,
    device_id: str,
    timeout_s: float,
    timestamp: Optional[str] = None,
    sign: Optional[str] = None,
) -> Dict[str, Any]:
    payload = {
        "typeCode": "UPLOAD_CHANNEL_FILE",
        "resourceName": file_name,
    }
    headers = build_signed_headers(
        payload=payload,
        token=token,
        device_id=device_id,
        timestamp=timestamp,
        sign=sign,
    )
    resp = requests.post(SIGNATURE_URL, headers=headers, json=payload, timeout=timeout_s)
    try:
        body: Any = resp.json()
    except Exception:
        body = {"text": resp.text}
    if not resp.ok:
        raise RuntimeError(f"getSignature http failed: status={resp.status_code}, body={body}")
    return unwrap_data(body)


def upload_by_presigned_put(
    *,
    put_url: str,
    file_path: pathlib.Path,
    content_type: str,
    timeout_s: float,
    extra_headers: Optional[Dict[str, str]] = None,
) -> None:
    headers = {"Content-Type": content_type}
    if extra_headers:
        headers.update(extra_headers)
    with file_path.open("rb") as f:
        resp = requests.put(put_url, data=f, headers=headers, timeout=timeout_s)
    resp.raise_for_status()


def upload_by_multipart_form(
    *,
    post_url: str,
    form_fields: Dict[str, Any],
    file_field_name: str,
    file_path: pathlib.Path,
    file_name: str,
    content_type: str,
    timeout_s: float,
) -> None:
    with file_path.open("rb") as f:
        files = {file_field_name: (file_name, f, content_type)}
        resp = requests.post(post_url, data=form_fields, files=files, timeout=timeout_s)
    resp.raise_for_status()


def public_url_from_signature(signature: Dict[str, Any]) -> str:
    public_url = pick(signature, "publicRelativeUrl", "publicUrl", "url")
    if not public_url:
        raise RuntimeError(f"signature missing public URL. keys={list(signature.keys())}")
    return str(public_url)


def resource_id_from_url(url: str) -> Optional[str]:
    parts = [part for part in urlparse(url).path.split("/") if part]
    if len(parts) >= 2:
        return parts[-2]
    return None


def upload_with_signature(
    *,
    signature: Dict[str, Any],
    file_path: pathlib.Path,
    timeout_s: float,
) -> str:
    file_name = file_path.name
    content_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
    public_url = public_url_from_signature(signature)

    put_url = pick(signature, "putUrl", "uploadUrl", "presignedUrl", "signedUrl")
    put_method = str(pick(signature, "method", "httpMethod") or "").upper()
    if put_url and (put_method in ("PUT", "") or "?" in str(put_url)):
        extra_headers = pick(signature, "headers", "uploadHeaders")
        upload_by_presigned_put(
            put_url=str(put_url),
            file_path=file_path,
            content_type=content_type,
            timeout_s=timeout_s,
            extra_headers=extra_headers if isinstance(extra_headers, dict) else None,
        )
        return public_url

    post_url = pick(signature, "host", "postUrl", "uploadHost", "endpoint")
    if not post_url:
        raise RuntimeError(f"signature missing upload host/url fields. keys={list(signature.keys())}")

    form: Dict[str, Any] = {}
    nested_form = pick(signature, "form", "fields", "postFields", "data")
    if isinstance(nested_form, dict):
        form.update(nested_form)

    for source_key, form_key in (
        ("objectKey", "key"),
        ("key", "key"),
        ("policy", "policy"),
        ("accessId", "OSSAccessKeyId"),
        ("OSSAccessKeyId", "OSSAccessKeyId"),
        ("accessKeyId", "OSSAccessKeyId"),
        ("signature", "signature"),
        ("callback", "callback"),
        ("securityToken", "x-oss-security-token"),
        ("x-oss-security-token", "x-oss-security-token"),
        ("stsToken", "x-oss-security-token"),
    ):
        value = pick(signature, source_key)
        if value and form_key not in form:
            form[form_key] = value

    upload_by_multipart_form(
        post_url=str(post_url),
        form_fields=form,
        file_field_name=str(pick(signature, "fileFieldName") or "file"),
        file_path=file_path,
        file_name=file_name,
        content_type=content_type,
        timeout_s=timeout_s,
    )
    return public_url


def build_file_item(*, file_path: pathlib.Path, signature: Dict[str, Any], public_url: str) -> Dict[str, Any]:
    resource_id = (
        pick(signature, "resourceId", "resourceID", "resourceKey", "id")
        or resource_id_from_url(public_url)
    )
    return {
        "uid": f"rc-upload-{int(time.time() * 1000)}-1",
        "name": file_path.name,
        "size": file_path.stat().st_size,
        "type": mimetypes.guess_type(file_path.name)[0] or "application/octet-stream",
        "resourceId": str(resource_id) if resource_id else "",
        "url": public_url,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate daily gateway sign, get RSS signature, and upload a file.")
    parser.add_argument("file", help="Local file path")
    parser.add_argument("--token", default=os.getenv("TOKEN") or os.getenv("RSS_TOKEN"), required=False)
    parser.add_argument("--device-id", default=os.getenv("DEVICE_ID", "9b1492106f58decb6af0c323ba469ac2"))
    parser.add_argument("--timestamp", help="Optional fixed timestamp for replay/debug. Default is current ms.")
    parser.add_argument("--sign", help="Optional manual sign override. Default is auto generated.")
    parser.add_argument("--timeout-s", type=float, default=60)
    parser.add_argument("--debug-signature", action="store_true")
    args = parser.parse_args()

    if not args.token:
        raise SystemExit("missing token. Pass --token or set TOKEN/RSS_TOKEN.")

    file_path = pathlib.Path(args.file).expanduser().resolve()
    if not file_path.is_file():
        raise SystemExit(f"file not found: {file_path}")

    signature = get_signature(
        file_name=file_path.name,
        token=args.token,
        device_id=args.device_id,
        timeout_s=args.timeout_s,
        timestamp=args.timestamp,
        sign=args.sign,
    )
    if args.debug_signature:
        print(json.dumps(signature, ensure_ascii=False, indent=2))

    public_url = upload_with_signature(signature=signature, file_path=file_path, timeout_s=args.timeout_s)
    file_item = build_file_item(file_path=file_path, signature=signature, public_url=public_url)
    print(json.dumps(file_item, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
