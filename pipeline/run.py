#!/usr/bin/env python3
"""一次跑完：抓標題 → 分析 → 更新索引。給 GitHub Actions 與本機使用。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analyze  # noqa: E402
import fetch  # noqa: E402


def purge_demo():
    """第一次抓真實資料前，清掉示範資料。"""
    for sub in ("raw", "daily"):
        for p in (analyze.DATA / sub).glob("*.json"):
            head = p.read_text(encoding="utf-8")[:400]
            if '"demo":true' in head.replace(" ", "") or '"mode":"demo"' in head:
                p.unlink()


if __name__ == "__main__":
    purge_demo()
    date = fetch.fetch_all()
    (analyze.DATA / "daily").mkdir(parents=True, exist_ok=True)
    analyze.analyze(date)
    analyze.write_index()  # 即使今天還沒資料也要有索引檔，部署才不會失敗
