"""下载 Olist 数据集（Kaggle）。

认证走 Kaggle API token（KGAT_ 开头）的 Bearer 方式，token 只从环境变量读，
不落盘、不打印。若返回 401/403，通常说明该 token 需要配 Kaggle 用户名，
此时改用 kaggle.json 或告知维护者补充用户名。
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings

DATASET = "olistbr/brazilian-ecommerce"
DOWNLOAD_URL = f"https://www.kaggle.com/api/v1/datasets/download/{DATASET}"


def main() -> None:
    parser = argparse.ArgumentParser(description="下载并解压 Olist 数据集")
    parser.add_argument("--out", default=str(settings.root_dir / "data" / "raw"))
    parser.add_argument("--keep-zip", action="store_true")
    args = parser.parse_args()

    token = settings.kaggle_api_token
    if not token:
        raise SystemExit("缺少 KAGGLE_API_TOKEN：请在 .env 中配置后重试")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    archive = out / "olist.zip"

    with requests.get(
        DOWNLOAD_URL,
        headers={"Authorization": f"Bearer {token}"},
        stream=True,
        timeout=120,
    ) as response:
        if response.status_code in (401, 403):
            raise SystemExit(
                f"Kaggle 认证失败（HTTP {response.status_code}）：该 token 可能需要配合 Kaggle 用户名，"
                "请提供用户名或改用 kaggle.json"
            )
        response.raise_for_status()
        with archive.open("wb") as fh:
            for chunk in response.iter_content(chunk_size=1 << 20):
                fh.write(chunk)

    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            if member.is_dir() or not member.filename.lower().endswith(".csv"):
                continue
            target = out / Path(member.filename).name
            with zf.open(member) as src, target.open("wb") as dst:
                dst.write(src.read())
            print(f"{target.name:<42} {target.stat().st_size / 1024 / 1024:>7.2f} MB")

    if not args.keep_zip:
        archive.unlink()
    print(f"解压完成 -> {out}")


if __name__ == "__main__":
    main()
