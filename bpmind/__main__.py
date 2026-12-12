"""用与网页相同的 JSON 请求在终端提问。"""

import argparse
import asyncio
from pathlib import Path

from pydantic import ValidationError

from . import model_store
from .coach import CoachError, answer
from .contracts import ChatRequest


def main() -> None:
    parser = argparse.ArgumentParser(description="读取 BP 局面和问题，调用本地配置的模型。")
    parser.add_argument("request", type=Path, help="含 context 和 messages 的 JSON 文件")
    parser.add_argument("--json", action="store_true", help="输出完整问答 JSON，包括已核对的候选证据")
    args = parser.parse_args()
    try:
        request = ChatRequest.model_validate_json(args.request.read_bytes())
        result = asyncio.run(answer(request, model_store.current().connection))
        print(result.model_dump_json(exclude_unset=True) if args.json else result.reply)
    except ValidationError:
        parser.exit(2, "BP 局面或消息格式无效。\n")
    except (OSError, CoachError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
