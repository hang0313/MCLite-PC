"""意见反馈：把内容整理成邮件草稿，交给系统邮件客户端；同时留一份本地副本。"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import webbrowser
from pathlib import Path

from . import config

EMAIL = "3102327602@qq.com"


def _clean(s: str, limit: int = 6000) -> str:
    s = str(s or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return s[:limit]


def send(body: dict) -> dict:
    text = _clean(body.get("text", ""))
    if not text:
        raise ValueError("先写点反馈内容")
    kind = _clean(body.get("type", "其他"), 40)
    contact = _clean(body.get("contact", ""), 120)
    info = bool(body.get("include_info", True))
    version = _clean(body.get("version", ""), 40)
    platform = _clean(body.get("platform", ""), 200)
    subject = f"[MCLite 反馈] {kind}"
    subject = subject.replace("\r", " ").replace("\n", " ")

    lines = [text, ""]
    if contact:
        lines += [f"联系方式：{contact}"]
    if info:
        lines += [f"版本：{version or '未知'}", f"环境：{platform or '未知'}"]
    body_text = "\n".join(lines)

    # 收件人固定写死；只允许生成本应用的反馈邮件，不接受前端指定收件人。
    mailto = ("mailto:" + EMAIL + "?subject=" + urllib.parse.quote(subject)
              + "&body=" + urllib.parse.quote(body_text))

    outdir = config.DATA / "feedback"
    try:
        outdir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = outdir / f"feedback-{stamp}.txt"
        path.write_text(f"收件人：{EMAIL}\n主题：{subject}\n\n{body_text}\n", encoding="utf-8")
    except OSError as e:
        raise RuntimeError(f"反馈副本保存失败：{e}")

    opened = False
    try:
        if os.name == "nt":
            os.startfile(mailto)  # type: ignore[attr-defined]
        else:
            webbrowser.open(mailto)
        opened = True
    except Exception:
        try:
            webbrowser.open(mailto)
            opened = True
        except Exception:
            opened = False
    return {"ok": True, "opened": opened, "email": EMAIL, "mailto": mailto,
            "saved": str(path), "message": "已生成邮件草稿" if opened else "邮件客户端没有打开，已保存草稿"}
