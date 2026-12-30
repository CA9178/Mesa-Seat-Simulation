"""仅管理 Streamlit 保存的交互实验库。"""
import json
import re
import shutil
from pathlib import Path


def delete_ui_run(root: Path, name: str, allowed: set[str]) -> None:
    """确认权限、目录边界和实验身份后删除一次完整的交互仿真。"""
    if name not in allowed or not re.fullmatch(r"ui-S[123]-\d{14}(?:\d{6})?", name):
        raise ValueError("无权删除该记录")
    path = root / name
    if root.name != "ui_runs" or path.resolve(strict=True) != path.absolute():
        raise ValueError("目录路径异常")
    # 拒绝目录链接、联接点及混入实验库的其他文件。
    entries = {p.name for p in path.iterdir()}
    if entries - {"manifest.json", "config.json", "writer.lock", "attempts"}:
        raise ValueError("实验库含额外文件")
    for item in path.iterdir():
        if item.is_symlink() or item.is_junction():
            raise ValueError("实验库含链接")
        if item.name != "attempts" and not item.is_file():
            raise ValueError("实验库结构异常")
    for item in (path / "attempts").iterdir():
        if item.is_symlink() or not item.is_file() or not re.fullmatch(r"[a-f0-9]{64}\.json", item.name):
            raise ValueError("运行文件异常")
    cfg = json.loads((path / "config.json").read_text(encoding="utf-8"))
    if cfg.get("payload", {}).get("experiment_id") != name or not (path / "manifest.json").is_file():
        raise ValueError("实验编号或清单异常")
    shutil.rmtree(path)
