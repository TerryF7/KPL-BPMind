"""由本机面板写入的单个模型连接。"""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .connection import PROVIDER_URLS, CoachError, ModelConnection, normalize_base_url

SETTINGS_FILE = Path.home() / ".config" / "bpmind" / "model-connection.json"


@dataclass(frozen=True)
class SavedConnection:
    id: str
    connection: ModelConnection

    def public(self) -> dict[str, str]:
        return {
            "id": self.id,
            "provider": self.connection.provider,
            "model": self.connection.model,
            "baseUrl": self.connection.endpoint,
        }


def load() -> SavedConnection | None:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if (not re.fullmatch(r"[0-9a-f]{32}", data["id"]) or data["provider"] not in PROVIDER_URLS
                or not re.fullmatch(r"[!-~]{1,160}", data["model"])
                or not re.fullmatch(r"[!-~]{1,2048}", data["apiKey"])):
            raise ValueError
        raw_base_url = data.get("baseUrl")
        base_url = normalize_base_url(raw_base_url) if raw_base_url is not None else PROVIDER_URLS[data["provider"]]
        return SavedConnection(data["id"], ModelConnection(data["provider"], data["model"], data["apiKey"], base_url))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        raise CoachError(503, "无法读取已保存的连接，请在 BP 助手里重新测试并保存。") from None


def save(connection: ModelConnection) -> SavedConnection:
    saved = SavedConnection(uuid4().hex, connection)
    temporary = None
    try:
        SETTINGS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=SETTINGS_FILE.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({**saved.public(), "apiKey": connection.api_key}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(SETTINGS_FILE)
    except OSError:
        raise CoachError(503, "模型测试成功，但无法写入本机配置，请检查当前用户的目录权限。") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return saved


def current(expected_id: str | None = None) -> SavedConnection:
    saved = load()
    if saved is None:
        raise CoachError(503, "请先在 BP 助手中输入 API Key 并测试连接。")
    if expected_id is not None and saved.id != expected_id:
        raise CoachError(409, "本机连接已更新，请刷新页面后重试。")
    return saved


def forget(expected_id: str) -> None:
    current(expected_id)
    try:
        SETTINGS_FILE.unlink(missing_ok=True)
    except OSError:
        raise CoachError(503, "无法删除已保存的连接，请检查目录权限。") from None
