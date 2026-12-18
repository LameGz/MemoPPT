"""Explicit, single-request image adapters. No network or child process during planning."""

from __future__ import annotations

import base64
import binascii
import json
import os
from pathlib import Path
import re
import subprocess
from urllib import error, parse, request


class _NoRedirect(request.HTTPRedirectHandler):
    # A redirected URL must never inherit credentials.
    def redirect_request(self, *args):
        return None


def _http(url, timeout, *, body=None, headers=None):
    try:
        parsed = parse.urlsplit(url)
        if (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in
                                             ("127.0.0.1", "localhost", "::1"))) or not parsed.hostname:
            raise ValueError("image_provider_requires_https_or_loopback")
        if parsed.username or parsed.password:
            raise ValueError("image_provider_use_environment_credentials")
        return request.build_opener(_NoRedirect).open(
            request.Request(url, data=body, headers=headers or {}), timeout=timeout)
    except error.HTTPError as e:
        # Gateways often echo prompts or secrets. Only return a short machine-readable code.
        code = ""
        try:
            raw = e.read(65536)
            if e.code == 403 and b"Image generation is not enabled for this group" in raw:
                raise ValueError("image_provider_group_disabled") from None
            detail = json.loads(raw).get("error", {})
            kind = detail.get("code") or detail.get("type")
            if kind in ("model_not_found", "unsupported_parameter", "invalid_request_error",
                        "unsupported_model", "insufficient_quota", "rate_limit_exceeded",
                        "model_not_supported", "invalid_api_key", "upstream_error"):
                code = ":" + kind
        except (json.JSONDecodeError, UnicodeError, AttributeError, OSError):
            pass
        finally:
            e.close()
        raise ValueError(f"image_provider_http_{e.code}{code}") from None
    except (OSError, TimeoutError):
        raise ValueError("image_provider_connection_failed") from None


def _decode(value):
    if not isinstance(value, str) or not value:
        raise ValueError("image_provider_no_image")
    if value.startswith("data:image/"):
        value = value.partition(",")[2]
    try:
        return base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("image_provider_invalid_base64") from None


def _responses_image(stream):
    """Read JSON or SSE, accepting only a finished image tool call, never a partial preview."""
    def image(item):
        if item.get("type") == "image_generation_call" and item.get("status") in (None, "completed"):
            return item.get("result")

    output = None
    if stream.headers.get_content_type() == "text/event-stream":
        for line in stream:
            if not line.startswith(b"data:") or line[5:].strip() in (b"[DONE]", b""):
                continue
            event = json.loads(line[5:])
            kind = event.get("type")
            if kind in ("response.failed", "error", "response.incomplete"):
                raise ValueError("image_provider_stream_failed")
            if kind == "response.output_item.done":
                output = image(event.get("item") or {}) or output
            if kind == "response.completed":
                response = event.get("response") or {}
                break
        else:
            response = {}
    else:
        response = json.load(stream)
    if response.get("status") in ("failed", "incomplete", "cancelled"):
        raise ValueError("image_provider_response_failed")
    for item in response.get("output") or []:
        output = image(item) or output
    return _decode(output)


def _expand(template, fields):
    if isinstance(template, dict):
        return {k: _expand(v, fields) for k, v in template.items()}
    if isinstance(template, list):
        return [_expand(v, fields) for v in template]
    if isinstance(template, str):
        if template.startswith("{") and template[1:-1] in fields and template.endswith("}"):
            return fields[template[1:-1]]
        return re.sub(r"\{(\w+)\}", lambda m: str(fields[m[1]]) if m[1] in fields else m[0], template)
    return template


def _result(data, config, root, timeout):
    path = config.get("result_path", "image_base64")
    try:
        for key in path.split(".") if path else []:
            data = data[int(key)] if isinstance(data, list) else data[key]
    except (KeyError, IndexError, ValueError, TypeError):
        raise ValueError("image_provider_result_path_missing") from None
    fmt = config.get("result_format", "base64")
    if fmt == "base64":
        return _decode(data)
    if fmt == "path" and root is not None and isinstance(data, str):
        file = (root / data).resolve()
        if not file.is_file() or root not in file.parents:
            raise ValueError("image_provider_expected_job_output")
        return file.read_bytes()
    if fmt == "url" and isinstance(data, str):
        host = parse.urlsplit(data).hostname
        hosts = config.get("download_hosts")
        if not host or not isinstance(hosts, list) or host not in hosts:
            raise ValueError("image_provider_download_host_not_allowed")
        with _http(data, timeout) as stream:
            return stream.read()
    raise ValueError("image_provider_result_format")


def _load_config(config_path):
    config_file = Path(config_path).resolve()
    try:
        cfg = json.loads(config_file.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError):
        raise ValueError("image_provider_invalid_config") from None
    if not isinstance(cfg, dict):
        raise ValueError("image_provider_invalid_config")
    timeout = cfg.get("timeout", 180)
    if type(timeout) is not int or not 1 <= timeout <= 900:
        raise ValueError("image_provider_invalid_timeout")
    return config_file, cfg, timeout


def _script(config_file, cfg, fields, timeout):
    argv = cfg.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
        raise ValueError("image_provider_invalid_argv")
    try:
        result = subprocess.run(argv, cwd=config_file.parent, shell=False, timeout=timeout,
                                input=json.dumps(fields, ensure_ascii=False).encode("utf-8"),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (subprocess.TimeoutExpired, OSError):
        raise ValueError("image_provider_io_failed") from None
    if result.returncode:
        raise ValueError(f"image_provider_script_exit_{result.returncode}")
    return result.stdout


def generate(config_path, job, workdir):
    """Use only an operator-specified config. User content never becomes shell syntax or a URL."""
    config_file, cfg, timeout = _load_config(config_path)
    mode = cfg.get("type")
    root = Path(workdir).resolve()
    model = cfg.get("model", "")
    fields = {**job, "model": model}
    try:
        if mode == "script":
            # The wrapper receives one UTF-8 job on stdin. Relative program paths use the config directory.
            root.mkdir(parents=True, exist_ok=True)
            fields["output_dir"] = str(root)
            result = _script(config_file, cfg, fields, timeout)
            if cfg.get("result_format") == "bytes":
                return result
            return _result(json.loads(result), cfg, root, timeout)
        if mode != "http":
            raise ValueError("image_provider_type_must_be_http_or_script")
        url = cfg.get("url") or os.environ.get(cfg.get("url_env", "MEMOPPT_IMAGE_ENDPOINT"))
        if not url:
            raise ValueError("image_provider_missing_endpoint")
        headers = {"Content-Type": "application/json"}
        key_env = cfg.get("key_env", "MEMOPPT_IMAGE_API_KEY")
        if key_env:
            key = os.environ.get(key_env)
            if not key:
                raise ValueError("image_provider_missing_environment_key")
            headers[cfg.get("key_header", "Authorization")] = cfg.get("key_prefix", "Bearer ") + key
        protocol = cfg.get("protocol", "json")
        if protocol == "responses":
            if not model:
                raise ValueError("image_provider_missing_model")
            tool = {"type": "image_generation", "quality": cfg.get("quality", "auto"),
                    "size": cfg.get("size", fields["size"]), "output_format": "png"}
            if cfg.get("image_model"):
                tool["model"] = cfg["image_model"]
            body = {"model": model, "store": False, "stream": cfg.get("stream", True),
                    "instructions": "Make one image with the image generation tool. Do not return SVG or code.",
                    "input": [{"role": "user", "content": [{"type": "input_text", "text": fields["prompt"]}]}],
                    "tools": [tool], "tool_choice": {"type": "image_generation"}}
        elif protocol == "json":
            if not isinstance(cfg.get("body"), dict):
                raise ValueError("image_provider_json_body_required")
            body = _expand(cfg["body"], fields)
        else:
            raise ValueError("image_provider_unknown_protocol")
        with _http(url, timeout, body=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers) as stream:
            if protocol == "responses":
                return _responses_image(stream)
            if cfg.get("result_format") == "bytes":
                return stream.read()
            return _result(json.load(stream), cfg, None, timeout)
    except (json.JSONDecodeError, UnicodeError, TypeError, AttributeError, KeyError):
        raise ValueError("image_provider_invalid_response_or_config") from None
    except (subprocess.TimeoutExpired, OSError):
        raise ValueError("image_provider_io_failed") from None
