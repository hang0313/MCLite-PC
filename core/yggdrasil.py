"""Yggdrasil 外置登录（authlib-injector）支持。

这是 Mojang 正版鉴权机制的通用实现，LittleSkin 等皮肤站提供兼容服务端。
登录走第三方认证源，启动游戏时注入 authlib-injector javaagent 把
Mojang 的鉴权地址替换成该认证源，从而加载皮肤/披风并在信任该源的服务器上鉴权。

注意：
- 这不是"把离线账号伪装成正版"，而是标准的第三方认证账号，需要用户自己在
  认证站注册账号并拥有角色；无法登录采用 Mojang 正版验证的服务器。
- 只支持 HTTPS 认证服务器（authlib-injector 要求），默认 LittleSkin。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import config, net

LITTLESKIN = "https://littleskin.cn/api/yggdrasil"
# 正常化用户输入的认证服务器地址（支持 ALI：输入 littleskin.cn 自动补全）
ALI_KNOWN = {
    "littleskin.cn": LITTLESKIN,
    "www.littleskin.cn": LITTLESKIN,
    "littleskin.cn/api/yggdrasil": LITTLESKIN,
}

# authlib-injector 官方分发（固定版本 + 校验）
INJECTOR_URL = "https://authlib-injector.yushi.moe/artifact/56/authlib-injector-1.2.8.jar"
INJECTOR_SHA256 = "9c7f4343e6c82034958ffb48c14a2cb0c85928be7283103ce17da00c6d5a7b10"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


class YggError(Exception):
    pass


def normalize_server(server: str) -> str:
    """把用户输入的地址normalize成完整的 Yggdrasil API 根地址。"""
    s = (server or "").strip().rstrip("/")
    if not s:
        return LITTLESKIN
    if s in ALI_KNOWN:
        return ALI_KNOWN[s]
    # 已带完整 API 路径
    if s.endswith("/api/yggdrasil"):
        return s
    if s.startswith(("http://", "https://")):
        host = urllib.parse.urlparse(s).netloc.lower()
        if host in ALI_KNOWN:
            return ALI_KNOWN[host]
        return s
    # 裸域名
    return ALI_KNOWN.get(s.lower(), "https://" + s)


def _post_json(url: str, body: dict, timeout: int = 20) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8")
    h = {"Content-Type": "application/json", "Accept": "application/json",
         "User-Agent": UA}
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, (json.loads(raw) if raw else {})
        except Exception:
            return e.code, {"error": raw[:300]}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": str(e)}


def _get_json(url: str, timeout: int = 20) -> tuple[int, dict]:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, {}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": str(e)}


def _err_msg(body: dict, code: int) -> str:
    msg = str(body.get("errorMessage") or body.get("error") or "")
    if "ForbiddenOperation" in msg or "Invalid" in msg or code == 403:
        return "邮箱或密码错误，或该账号被限制登录。"
    if code == 0:
        return f"无法连接认证服务器：{body.get('error', '网络错误')}"
    return msg[:200] or f"认证失败（HTTP {code}）"


def authenticate(server: str, username: str, password: str,
                 client_token: str | None = None) -> dict:
    """用邮箱/密码登录，返回账号信息（含角色列表）。"""
    api = normalize_server(server)
    if not username.strip() or not password:
        raise YggError("请输入邮箱和密码")
    ct = client_token or __import__("uuid").uuid4().hex
    code, body = _post_json(api + "/authserver/authenticate", {
        "agent": {"name": "Minecraft", "version": 1},
        "username": username.strip(),
        "password": password,
        "clientToken": ct,
        "requestUser": False,
    })
    if code != 200 or "accessToken" not in body:
        raise YggError(_err_msg(body, code))
    profiles = body.get("availableProfiles") or []
    selected = body.get("selectedProfile") or (profiles[0] if profiles else None)
    if not profiles and not selected:
        raise YggError("登录成功，但该账号下没有游戏角色。请先到皮肤站创建角色。")
    return {
        "access_token": body["accessToken"],
        "client_token": body.get("clientToken", ct),
        "api_root": api,
        "username": username.strip(),
        "profiles": [{"id": p.get("id", ""), "name": p.get("name", "")} for p in profiles],
        "selected": ({"id": selected["id"], "name": selected.get("name", "")}
                     if selected else {}),
    }


def validate(api_root: str, access_token: str, client_token: str = "") -> bool:
    body = {"accessToken": access_token}
    if client_token:
        body["clientToken"] = client_token
    code, _ = _post_json(normalize_server(api_root) + "/authserver/validate", body)
    return code == 204


def invalidate(api_root: str, access_token: str, client_token: str = "") -> None:
    body = {"accessToken": access_token}
    if client_token:
        body["clientToken"] = client_token
    _post_json(normalize_server(api_root) + "/authserver/invalidate", body)


def textures(api_root: str, uuid: str) -> dict:
    """取角色皮肤/披风。返回 {skin, cape, slim}，URL 或空。"""
    code, body = _get_json(
        normalize_server(api_root) + "/sessionserver/session/minecraft/profile/"
        + urllib.parse.quote(uuid.replace("-", "")) + "?unsigned=false"
    )
    if code != 200:
        return {"skin": "", "cape": "", "slim": False}
    for p in body.get("properties") or []:
        if p.get("name") != "textures" or not p.get("value"):
            continue
        try:
            raw = base64.b64decode(p["value"] + "===").decode("utf-8", "replace")
            data = json.loads(raw)
        except Exception:
            continue
        tx = data.get("textures") or {}
        skin = (tx.get("SKIN") or {}).get("url", "")
        cape = (tx.get("CAPE") or {}).get("url", "")
        slim = ((tx.get("SKIN") or {}).get("metadata") or {}).get("model") == "slim"
        return {"skin": skin, "cape": cape, "slim": slim}
    return {"skin": "", "cape": "", "slim": False}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def injector_dir() -> Path:
    d = config.DATA / "authlib"
    d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_injector(force: bool = False) -> Path:
    """确保 authlib-injector jar 存在且校验通过，必要时下载。"""
    dest = injector_dir() / "authlib-injector.jar"
    if dest.exists() and not force:
        if not INJECTOR_SHA256 or _sha256(dest).lower() == INJECTOR_SHA256.lower():
            return dest
    net.download(INJECTOR_URL, dest, timeout=180)
    if INJECTOR_SHA256 and _sha256(dest).lower() != INJECTOR_SHA256.lower():
        raise YggError("authlib-injector 校验失败，请重试或更换网络。")
    return dest


def injector_path() -> Path | None:
    p = injector_dir() / "authlib-injector.jar"
    return p if p.exists() else None


def javaagent_arg(jar: Path | None = None, api_root: str = LITTLESKIN) -> str:
    jar = jar or injector_path() or injector_dir() / "authlib-injector.jar"
    # Windows 路径含空格/分号时用引号包裹
    j = str(jar)
    if " " in j:
        j = '"' + j + '"'
    return f"-javaagent:{j}={api_root}"
