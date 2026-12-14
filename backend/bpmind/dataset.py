"""兼容已有的本地评估脚本。新调用方直接使用 kpl_core.dataset。"""

from kpl_core.dataset import ASSET, GITHUB, RELEASE, SHA256, SIZE, VERSION, check, connect, digest, resolve_database

__all__ = ["ASSET", "GITHUB", "RELEASE", "SHA256", "SIZE", "VERSION", "check", "connect", "digest", "resolve_database"]
