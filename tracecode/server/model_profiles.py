"""Per-user model endpoints. Only opaque IDs are submitted with workspace runs."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import closing
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from tracecode.config import Settings
from tracecode.models import ModelBinding

LOCAL = {"127.0.0.1", "localhost", "::1"}
MODEL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,127}$"


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    base_url: str = Field(min_length=1, max_length=512)
    api_key: SecretStr = Field(repr=False)

    @field_validator("base_url")
    @classmethod
    def clean_url(cls, raw: str) -> str:
        url = urlsplit(raw)
        if (not url.hostname or url.username is not None or url.password is not None
                or url.scheme not in ("http", "https") or (url.scheme == "http" and url.hostname not in LOCAL)
                or any(c in raw for c in "\\?#") or not raw.isascii()
                or any(c.isspace() or ord(c) < 32 for c in raw) or url.port == 0):
            raise ValueError("invalid base URL")
        base = raw.rstrip("/")
        for suffix in ("/chat/completions", "/responses", "/models"):
            if base.endswith(suffix):
                return base[:-len(suffix)].rstrip("/")
        return base

    @model_validator(mode="after")
    def valid_key(self):
        key = self.api_key.get_secret_value()
        if not re.fullmatch(r"[!-~]{1,4096}", key) or (len(key) >= 8 and key in self.base_url):
            raise ValueError("invalid key")
        return self


class ModelDraft(Endpoint):
    name: str = Field(default="", max_length=48)
    models: list[str] = Field(min_length=1, max_length=32)
    api_mode: Literal["auto", "chat", "responses"] = "auto"
    input_rate: float | None = Field(default=None, ge=0, le=1e6)
    output_rate: float | None = Field(default=None, ge=0, le=1e6)

    @model_validator(mode="after")
    def valid_models(self):
        if any(not re.fullmatch(MODEL_PATTERN, m) for m in self.models) or len(set(self.models)) != len(self.models):
            raise ValueError("invalid model IDs")
        if (self.input_rate is None) != (self.output_rate is None):
            raise ValueError("both prices are required")
        key = self.api_key.get_secret_value()
        if len(key) >= 8 and any(key in v for v in [self.name, *self.models]):
            raise ValueError("key in public fields")
        return self


class Profile(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    name: str
    model: str
    base_url: str
    api_key: SecretStr = Field(repr=False)
    api_mode: Literal["auto", "chat", "responses"]
    input_rate: float | None = None
    output_rate: float | None = None

    def binding(self) -> ModelBinding:
        return ModelBinding(profile_id=self.id, name=self.name, input_rate=self.input_rate, output_rate=self.output_rate)

    def public(self) -> dict:
        # Do not expose environment URLs (some private relays embed credentials).
        return {**self.model_dump(exclude={"api_key", "base_url"}),
                "base_url": self.base_url if self.id != "default" else "",
                "configured": bool(self.api_key.get_secret_value() and
                                   not self.api_key.get_secret_value().startswith("sk-your-"))}


def _protect(data: bytes, *, decrypt: bool = False) -> bytes:
    """Windows DPAPI, current user, no interactive prompts."""
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    result = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Unable to access Windows credential protection")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.WinDLL("kernel32").LocalFree(ctypes.c_void_p(result.data))


class ProfileStore:
    """Encrypt the entire profile, binding URL, model and secret together."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.lock = threading.RLock()
        self.memory: dict[str, Profile] = {}
        self.path: Path | None = None
        if os.name == "nt" and os.getenv("LOCALAPPDATA"):
            namespace = hashlib.sha256(str(settings.db_path.resolve()).casefold().encode()).hexdigest()[:24]
            self.path = Path(os.environ["LOCALAPPDATA"]) / "TraceCode" / "models" / (namespace + ".db")

    def default(self) -> Profile:
        cfg = self.settings
        return Profile(id="default", name="环境配置", base_url=cfg.openai_base_url, model=cfg.model,
                       api_key=SecretStr(cfg.openai_api_key), api_mode=cfg.api_mode,
                       input_rate=cfg.input_cost_per_1m_usd * cfg.usd_to_cny,
                       output_rate=cfg.output_cost_per_1m_usd * cfg.usd_to_cny)

    def _connect(self):
        assert self.path is not None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE IF NOT EXISTS profiles (id TEXT PRIMARY KEY, record BLOB NOT NULL)")
        return db

    def all(self) -> list[Profile]:
        with self.lock:
            if self.path is None:
                return [self.default(), *self.memory.values()]
            if not self.path.exists():
                return [self.default()]
            with closing(self._connect()) as db:
                rows = db.execute("SELECT record FROM profiles ORDER BY rowid").fetchall()
            return [self.default(), *(Profile.model_validate_json(_protect(row[0], decrypt=True)) for row in rows)]

    def resolve(self, profile_id: str) -> Profile:
        if profile_id == "default":
            return self.default()
        for profile in self.all():
            if profile.id == profile_id:
                return profile
        raise ValueError("模型配置已删除或不存在，请重新选择模型。")

    def add(self, draft: ModelDraft) -> list[Profile]:
        profiles = [
            Profile(id=uuid.uuid4().hex, name=draft.name or urlsplit(draft.base_url).netloc,
                    model=model, **draft.model_dump(exclude={"models", "name"}))
            for model in draft.models
        ]
        with self.lock:
            if self.path is None:
                self.memory.update((p.id, p) for p in profiles)
            else:
                with closing(self._connect()) as db, db:
                    for profile in profiles:
                        raw = {**profile.model_dump(), "api_key": profile.api_key.get_secret_value()}
                        db.execute("INSERT INTO profiles VALUES (?, ?)",
                                   (profile.id, _protect(json.dumps(raw).encode())))
        return profiles

    def remove(self, profile_id: str) -> bool:
        if profile_id == "default":
            return False
        with self.lock:
            if self.path is None:
                return self.memory.pop(profile_id, None) is not None
            with closing(self._connect()) as db, db:
                return db.execute("DELETE FROM profiles WHERE id=?", (profile_id,)).rowcount > 0
