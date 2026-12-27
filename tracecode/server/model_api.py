"""Local-only model configuration and bounded, tool-free prompt comparisons."""
from __future__ import annotations

import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from tracecode.llm.base import is_prompt_too_long_error
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.server.model_profiles import LOCAL, MODEL_PATTERN, Endpoint, ModelDraft, Profile, ProfileStore


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=8000)
    profile_ids: list[str] = Field(min_length=1, max_length=4)


def safe_error(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
    if status == 401 or status == 403:
        return "模型服务拒绝访问，请检查密钥和调用权限。"
    if status == 429:
        return "请求受限，请检查额度或稍后重试。"
    if status == 404:
        return "未找到模型或接口，请核对地址、模型 ID 和协议。"
    if is_prompt_too_long_error(exc):
        return "请求超出上下文限制 (context_length_exceeded)。"
    if isinstance(status, int):
        return f"模型服务返回 HTTP {status}，请检查接口配置。"
    return "模型请求失败，请检查地址、网络和协议兼容性。"


class ProviderError(RuntimeError):
    pass


class ProfileClient(OpenAIRelayClient):
    """Never include a provider's raw error response in an event or trace."""

    def __init__(self, profile: Profile, *, probe: bool = False):
        self._secret = profile.api_key
        super().__init__(base_url=profile.base_url, api_key=profile.api_key.get_secret_value(),
                         model=profile.model, api_mode=profile.api_mode, timeout_sec=40 if probe else 120,
                         max_retries=0 if probe else 2, output_limit=512 if probe else None,
                         restrict_redirects=True)

    def generate(self, messages, tools, *, on_text_delta=None):
        key = self._secret.get_secret_value()
        pending = ""

        def emit(chunk: str) -> None:
            # A provider can echo a key across two separate streaming chunks.
            nonlocal pending
            clean = (pending + chunk).replace(key, "[已隐藏]")
            size = min(len(clean), len(key) - 1)
            while size and not clean.endswith(key[:size]):
                size -= 1
            pending = clean[-size:] if size else ""
            if len(clean) > size:
                on_text_delta(clean[:len(clean) - size])

        try:
            guarded = len(key) >= 8
            result = super().generate(messages, tools, on_text_delta=emit if guarded and on_text_delta else on_text_delta)
            if pending:
                on_text_delta(pending)
            if guarded:
                result.text = result.text.replace(key, "[已隐藏]")
                if key in str(result.raw_items) or key in str(result.tool_calls):
                    raise ValueError("Private credential in model response")
            return result
        except Exception as exc:
            raise ProviderError(safe_error(exc)) from None


def compare_one(profile: Profile, prompt: str) -> dict:
    started = time.monotonic()
    data: dict[str, Any] = {"profile_id": profile.id, "name": profile.name, "model": profile.model}
    try:
        client = ProfileClient(profile, probe=True)
        try:
            answer = client.generate([{"role": "user", "content": prompt}], [])
        finally:
            client.close()
        if not answer.text.strip():
            raise ProviderError("未收到文本回复，可能已达到 512 Token 输出上限。")
        usage = answer.usage
        cost = None
        if profile.input_rate is not None and profile.output_rate is not None and usage.total_tokens:
            cost = (usage.prompt_tokens * profile.input_rate + usage.completion_tokens * profile.output_rate) / 1e6
        data.update(ok=True, text=answer.text[:16000], api_mode=answer.api_mode_used,
                    usage=usage.model_dump(), cost_cny=cost)
    except ProviderError as exc:
        data.update(ok=False, error=str(exc))
    except Exception as exc:
        data.update(ok=False, error=safe_error(exc))
    data["duration_ms"] = int((time.monotonic() - started) * 1000)
    return data


def _discover(endpoint: Endpoint) -> list[str]:
    key = endpoint.api_key.get_secret_value()
    try:
        local = urlsplit(endpoint.base_url).hostname in LOCAL
        with httpx.Client(timeout=12, follow_redirects=False, trust_env=not local) as client:
            result = client.get(endpoint.base_url + "/models", headers={"Authorization": f"Bearer {key}"})
            result.raise_for_status()
            rows = result.json()["data"]
            names = sorted({row["id"] for row in rows if isinstance(row, dict)
                            and isinstance(row.get("id"), str) and re.fullmatch(MODEL_PATTERN, row["id"])
                            and (len(key) < 8 or key not in row["id"])})
            if not names:
                raise ValueError()
            return names[:1500]
    except Exception as exc:
        raise HTTPException(400, safe_error(exc) + " 也可以手动填写模型 ID。") from None


def require_local(request: Request):
    if (request.url.hostname not in LOCAL or not request.client or request.client.host not in LOCAL
            or request.headers.get("x-tracecode-client") != "workbench"):
        raise HTTPException(403, "请从本机工作台访问模型配置。")


async def _payload(request: Request, cls):
    # FastAPI's default 422 response includes invalid inputs. Do not echo API keys.
    try:
        if "application/json" not in request.headers.get("content-type", ""):
            raise ValueError()
        return cls.model_validate_json(await request.body())
    except ValueError:
        raise HTTPException(400, "请检查模型 ID、密钥和费率。服务地址需要 HTTPS，本机可用 HTTP，不能包含查询参数。") from None


def model_router(store: ProfileStore) -> APIRouter:
    router = APIRouter(prefix="/api/model-profiles", dependencies=[Depends(require_local)])

    @router.get("")
    def index(response: Response):
        response.headers["Cache-Control"] = "no-store"
        try:
            return {"profiles": [p.public() for p in store.all()],
                    "storage": "windows" if store.path else "memory"}
        except (OSError, sqlite3.Error, ValidationError):
            raise HTTPException(503, "无法读取本地模型配置。") from None

    @router.post("/discover")
    async def discover(request: Request):
        endpoint = await _payload(request, Endpoint)
        return {"models": await run_in_threadpool(_discover, endpoint)}

    @router.post("", status_code=201)
    async def save(request: Request):
        draft = await _payload(request, ModelDraft)
        try:
            profiles = await run_in_threadpool(store.add, draft)
        except (OSError, sqlite3.Error, ValidationError):
            raise HTTPException(503, "无法安全保存配置，请检查当前用户的存储权限。") from None
        return [p.public() for p in profiles]

    @router.delete("/{profile_id}")
    def delete(profile_id: str):
        if not store.remove(profile_id):
            raise HTTPException(404, "该配置不存在或不可删除。")
        return {"deleted": True}

    @router.post("/compare")
    def compare(body: Comparison, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if len(set(body.profile_ids)) != len(body.profile_ids):
            raise HTTPException(400, "请勿重复选择同一配置。")
        try:
            profiles = [store.resolve(pid) for pid in body.profile_ids]
        except ValueError:
            raise HTTPException(400, "模型配置不可用，请重新选择。") from None
        if not all(p.public()["configured"] for p in profiles):
            raise HTTPException(400, "有模型尚未配置密钥。")
        with ThreadPoolExecutor(max_workers=len(profiles)) as pool:
            return list(pool.map(lambda p: compare_one(p, body.prompt), profiles))

    return router
