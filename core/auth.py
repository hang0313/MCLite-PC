"""账号系统：微软正版登录（Device Code Flow）与离线账号。"""
from __future__ import annotations

import hashlib
import re
import time
import urllib.parse
import uuid as uuidlib
from pathlib import Path

from . import config, net

DEVICE_CODE_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/devicecode"
TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
XBL_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_URL = "https://xsts.authbox.xboxlive.com/xsts/authorize".replace("authbox", "auth")
MC_LOGIN_URL = "https://api.minecraftservices.com/authentication/login_with_xbox"
MC_PROFILE_URL = "https://api.minecraftservices.com/minecraft/profile"
MC_ENTITLEMENTS = "https://api.minecraftservices.com/entitlements/mcstore"

SCOPE = "XboxLive.signin offline_access"

XERR_MSG = {
    "2148916233": "该微软账号没有 Xbox 档案，请先到 xbox.com 创建档案后再登录。",
    "2148916235": "该账号所在地区不支持 Xbox Live。",
    "2148916236": "该账号需要完成成人验证（地区限制）。",
    "2148916237": "该账号需要完成成人验证（地区限制）。",
    "2148916238": "该账号被判定为未成年人，需要由家庭组中的成年人添加到家庭组后才能登录。",
}


class AuthError(Exception):
    pass


# ---------------- 离线账号 ----------------

def offline_uuid(name: str) -> str:
    """与 Java 的 UUID.nameUUIDFromBytes("OfflinePlayer:"+name) 一致。"""
    digest = bytearray(hashlib.md5(("OfflinePlayer:" + name).encode("utf-8")).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30  # version 3
    digest[8] = (digest[8] & 0x3F) | 0x80  # variant
    return str(uuidlib.UUID(bytes=bytes(digest)))


def create_offline(name: str) -> dict:
    name = name.strip()
    if not (3 <= len(name) <= 16):
        raise AuthError("角色名长度需为 3-16 个字符")
    if not all(c.isalnum() or c == "_" for c in name):
        raise AuthError("角色名只能包含字母、数字和下划线")
    return {
        "id": "offline:" + name.lower(),
        "type": "offline",
        "name": name,
        "uuid": offline_uuid(name),
        "access_token": "0",
        "created": int(time.time()),
    }


# ---------------- 微软登录 ----------------

CLIENT_ID_HELP = (
    "正版登录需要你自己的 Azure 应用 Client ID（启用公共客户端流，"
    "并向 Mojang 提交 AppID 白名单申请）。请到「设置 → 微软应用 Client ID」填写。"
)


def _client_id() -> str:
    cid = (config.load().get("client_id") or "").strip()
    if not cid:
        raise AuthError(CLIENT_ID_HELP)
    return cid


def start_device_flow() -> dict:
    cid = _client_id()
    code, body = net.post_form(DEVICE_CODE_URL, {
        "client_id": cid,
        "scope": SCOPE,
    })
    if code != 200 or "device_code" not in body:
        desc = body.get("error_description") or body.get("error") or f"HTTP {code}"
        if "AADSTS700016" in desc:
            raise AuthError("Client ID 不存在或不属于可用的租户。请检查设置中的微软应用 Client ID。" )
        raise AuthError(f"无法发起微软登录：{desc.splitlines()[0]}")
    return {
        "device_code": body["device_code"],
        "user_code": body.get("user_code", ""),
        "verification_uri": body.get("verification_uri", "https://microsoft.com/link"),
        "expires_in": body.get("expires_in", 900),
        "interval": body.get("interval", 5),
        "message": body.get("message", ""),
    }


def poll_device_flow(device_code: str) -> dict:
    """返回 {status: pending|ok|error, ...}。"""
    cfg = config.load()
    cid = _client_id()
    code, body = net.post_form(TOKEN_URL, {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "client_id": cid,
        "device_code": device_code,
    })
    if code == 200 and body.get("access_token"):
        return {"status": "ok", "tokens": body}
    err = body.get("error", "")
    if err in ("authorization_pending", "slow_down"):
        return {"status": "pending"}
    if err == "expired_token":
        raise AuthError("登录代码已过期，请重新开始。")
    if err == "authorization_declined":
        raise AuthError("登录被拒绝。")
    desc = body.get("error_description") or err or f"HTTP {code}"
    raise AuthError(f"微软登录失败：{desc.splitlines()[0] if desc else code}")


def _xbox_token(ms_access: str) -> tuple[str, str]:
    code, body = net.get_json_allow_error(XBL_URL, {
        "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com",
                       "RpsTicket": f"d={ms_access}"},
        "RelyingParty": "http://auth.xboxlive.com",
        "TokenType": "JWT",
    }, headers={"Accept": "application/json"})
    if code != 200 or "Token" not in body:
        raise AuthError("Xbox Live 认证失败（第一步），请检查网络。")
    xbl = body["Token"]
    uhs = body.get("DisplayClaims", {}).get("xui", [{}])[0].get("uhs", "")

    code, body = net.get_json_allow_error(XSTS_URL, {
        "Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl]},
        "RelyingParty": "rp://api.minecraftservices.com/",
        "TokenType": "JWT",
    }, headers={"Accept": "application/json"})
    if code != 200 or "Token" not in body:
        xerr = str(body.get("XErr", ""))
        msg = XERR_MSG.get(xerr)
        if not msg:
            msg = f"Xbox 安全令牌获取失败（XErr={xerr or code}）。"
        raise AuthError(msg)
    return body["Token"], uhs


def _mc_profile(xsts: str, uhs: str, ms_refresh: str, ms_access: str) -> dict:
    code, body = net.get_json_allow_error(MC_LOGIN_URL, {
        "identityToken": f"XBL3.0 x={uhs};{xsts}"
    }, headers={"Accept": "application/json"})
    if code != 200 or "access_token" not in body:
        detail = str(body.get("errorMessage") or body.get("error") or "")
        if "app registration" in detail.lower() or code == 403:
            raise AuthError(
                "微软账号验证通过，但 Mojang 拒绝了这个应用 ID："
                "当前 Client ID 尚未加入 Minecraft 应用白名单。"
                "请到 https://aka.ms/mce-reviewappid 提交申请，审核通过后重试。"
            )
        raise AuthError(f"Minecraft 服务登录失败（HTTP {code}）{detail[:120]}")
    mc_token = body["access_token"]

    code, prof = net.get_json_allow_error(MC_PROFILE_URL, headers={
        "Authorization": f"Bearer {mc_token}", "Accept": "application/json"})
    if code == 404:
        raise AuthError("该微软账号没有购买 Minecraft: Java Edition。")
    if code != 200 or "id" not in prof:
        raise AuthError(f"读取 Minecraft 档案失败（HTTP {code}）。")

    uid = prof["id"]
    pretty = f"{uid[0:8]}-{uid[8:12]}-{uid[12:16]}-{uid[16:20]}-{uid[20:32]}"
    return {
        "id": "ms:" + uid,
        "type": "microsoft",
        "name": prof.get("name", "Player"),
        "uuid": pretty,
        "access_token": mc_token,
        "expires_at": int(time.time()) + int(body.get("expires_in", 86400)),
        "ms_access": ms_access,
        "ms_refresh": ms_refresh,
        "xuid": uhs,
        "skins": [s.get("url") for s in (prof.get("skins") or []) if s.get("url")],
        "created": int(time.time()),
    }


def finish_login(tokens: dict) -> dict:
    ms_access = tokens.get("access_token")
    ms_refresh = tokens.get("refresh_token", "")
    if not ms_access:
        raise AuthError("微软返回的令牌无效。")
    xsts, uhs = _xbox_token(ms_access)
    return _mc_profile(xsts, uhs, ms_refresh, ms_access)


# ---------------- Yggdrasil 外置登录 ----------------

def create_yggdrasil(auth_result: dict, profile: dict) -> dict:
    """把 Yggdrasil 登录结果 + 选定角色转成本启动器的账号记录。"""
    from . import yggdrasil
    uid = str(profile.get("id", "")).replace("-", "")
    pretty = (f"{uid[0:8]}-{uid[8:12]}-{uid[12:16]}-{uid[16:20]}-{uid[20:32]}"
              if len(uid) == 32 else uid)
    api = auth_result.get("api_root", yggdrasil.LITTLESKIN)
    tx = yggdrasil.textures(api, uid)
    return {
        "id": "ygg:" + api + ":" + uid,
        "type": "yggdrasil",
        "name": profile.get("name", "Player"),
        "uuid": pretty,
        "access_token": auth_result.get("access_token", ""),
        "client_token": auth_result.get("client_token", ""),
        "api_root": api,
        "ygg_user": auth_result.get("username", ""),
        "skin": tx.get("skin", ""),
        "cape": tx.get("cape", ""),
        "slim": bool(tx.get("slim")),
        "created": int(time.time()),
    }


def refresh_yggdrasil(acc: dict) -> dict:
    """外置账号令牌一般长期有效，这里仅保留接口（未来可扩展 validate/refresh）。"""
    return acc


def refresh_account(acc: dict) -> dict:
    if acc.get("type") != "microsoft" or not acc.get("ms_refresh"):
        return acc
    cfg = config.load()
    cid = _client_id()
    code, body = net.post_form(TOKEN_URL, {
        "grant_type": "refresh_token",
        "client_id": cid,
        "refresh_token": acc["ms_refresh"],
        "scope": SCOPE,
    })
    if code != 200 or "access_token" not in body:
        raise AuthError("正版账号令牌已失效，请重新登录。")
    xsts, uhs = _xbox_token(body["access_token"])
    new = _mc_profile(xsts, uhs, body.get("refresh_token", acc["ms_refresh"]),
                      body["access_token"])
    new["created"] = acc.get("created", int(time.time()))
    return new


def ensure_valid(acc: dict) -> dict:
    """确保 token 有效，返回（可能刷新后的）账号。"""
    if acc.get("type") != "microsoft":
        return acc
    if acc.get("expires_at", 0) - 120 > time.time():
        return acc
    try:
        return refresh_account(acc)
    except Exception:
        return acc


# ---------------- 账号存储 ----------------

def list_accounts() -> list[dict]:
    out = []
    for a in config.load_accounts():
        skin = a.get("skin") or (a.get("skins") or [None])[0]
        out.append({
            "id": a.get("id"), "type": a.get("type"), "name": a.get("name"),
            "uuid": a.get("uuid"), "skin": skin,
            "slim": bool(a.get("slim")),
            "api_root": a.get("api_root", ""),
            "expires_at": a.get("expires_at"),
        })
    return out


def add_account(acc: dict) -> list[dict]:
    accs = [a for a in config.load_accounts() if a.get("id") != acc.get("id")]
    accs.insert(0, acc)
    config.save_accounts(accs)
    return list_accounts()


def remove_account(acc_id: str) -> list[dict]:
    config.save_accounts([a for a in config.load_accounts() if a.get("id") != acc_id])
    return list_accounts()


def get_account(acc_id: str) -> dict | None:
    return next((a for a in config.load_accounts() if a.get("id") == acc_id), None)


def update_account(acc: dict) -> None:
    accs = config.load_accounts()
    for i, a in enumerate(accs):
        if a.get("id") == acc.get("id"):
            accs[i] = acc
            break
    else:
        accs.insert(0, acc)
    config.save_accounts(accs)


# ---------------- 自定义皮肤（本地/离线账号） ----------------

def skin_dir() -> Path:
    d = config.DATA / "skins"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _skin_file(acc_id: str) -> Path:
    safe = re.sub(r"[^0-9A-Za-z_.-]+", "_", acc_id)[:80]
    return skin_dir() / (safe + ".png")


def set_account_skin(acc_id: str, source: str) -> dict:
    """为账号设置自定义皮肤。

    source 可以是 http(s) 图片地址，也可以是本机 png 文件路径。
    皮肤图片会被规范化保存到 data/skins/，并通过 /api/skin 提供服务。
    """
    from . import net

    acc = get_account(acc_id)
    if not acc:
        raise ValueError("账号不存在")
    src = (source or "").strip().strip('"')
    if not src:
        raise ValueError("请输入皮肤图片地址或本机路径")

    if src.lower().startswith(("http://", "https://")):
        try:
            data = net.get_bytes(src, timeout=30)
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"皮肤下载失败：{e}") from e
    else:
        p = Path(src).expanduser()
        if not p.is_file():
            raise ValueError(f"找不到该文件：{p}")
        if p.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("文件过大（限 8 MB 以内的 PNG）")
        data = p.read_bytes()

    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是有效的 PNG 图片（Minecraft 皮肤必须是 PNG）")

    dest = _skin_file(acc_id)
    dest.write_bytes(data)

    acc["skin"] = f"/api/skin?id={urllib.parse.quote(acc_id)}&t={int(time.time())}"
    acc["skin_custom"] = True
    update_account(acc)
    return {"accounts": list_accounts(), "skin": acc["skin"]}


def clear_account_skin(acc_id: str) -> dict:
    acc = get_account(acc_id)
    if not acc:
        raise ValueError("账号不存在")
    f = _skin_file(acc_id)
    if f.exists():
        try:
            f.unlink()
        except OSError:
            pass
    if acc.get("type") == "yggdrasil":
        # 外置账号回退到皮肤站同步的皮肤
        from . import yggdrasil
        tx = yggdrasil.textures(acc.get("api_root", ""), acc.get("uuid", ""))
        acc["skin"] = tx.get("skin", "")
        acc["cape"] = tx.get("cape", "")
        acc["slim"] = bool(tx.get("slim"))
    else:
        acc["skin"] = ""
    acc["skin_custom"] = False
    update_account(acc)
    return {"accounts": list_accounts(), "skin": acc.get("skin", "")}


def account_skin_bytes(acc_id: str) -> bytes | None:
    f = _skin_file(acc_id)
    if f.is_file():
        return f.read_bytes()
    return None
