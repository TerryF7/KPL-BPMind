"""用与网页相同的 JSON 请求在终端提问。"""

import argparse
import asyncio
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from .draft.checks import LaneCheck
from .model import store as model_store
from .model.connection import CoachError
from .schemas import ChatRequest
from .services.coach import consult


def main() -> None:
    parser = argparse.ArgumentParser(description="按局面核对分路或向已配置的模型提问。")
    parser.add_argument("request", type=Path, help="含 context 和 check 或 messages 的 JSON 文件")
    parser.add_argument("--json", action="store_true", help="输出完整问答 JSON，包括已核对的候选证据")
    args = parser.parse_args()
    try:
        request = TypeAdapter(ChatRequest | LaneCheck).validate_json(args.request.read_bytes())
        result = asyncio.run(consult(request, lambda: model_store.current().connection))
        print(result.model_dump_json(exclude_unset=True) if args.json else result.reply)
    except ValidationError:
        parser.exit(2, "BP 局面或消息格式无效。\n")
    except (OSError, CoachError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
