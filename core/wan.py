"""跨网络联机：不用同一个局域网也能让朋友连进来。

手机版 dev 过一遍的那套逻辑，桌面版重写一份（不共享代码，但行为对齐）：

    wan_addrs()      本机地址分类：内网 v4 / 公网 v6，哪条能用在哪
    listening()      这些端口本机在不在听（房间/服务端开没开）
    probe()          反连一次对方的地址，把「通不通」变成确定结论
    upnp_open()      让路由器自己开端口（UPnP / IGD），成功后外网地址可分发
    public_ipv4()    查公网地址，顺便判断是不是运营商大内网（CGNAT）

为什么不直接让用户做端口映射：多数人卡在最后一步，而家用路由器大多默认开
UPnP，程序发一条 AddPortMapping 就能自己搞定，这才是「不用局域网」的默认路径。
"""
from __future__ import annotations

import http.client
import re
import socket
import struct
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

UA = "MCLite/2.6 (Windows)"
RAKNET_MAGIC = bytes.fromhex("00ffff00fefefefefdfdfdfd12345678")
SSDP_ADDR = ("239.255.255.250", 1900)

IP_SOURCES = (
    "https://4.ipw.cn",
    "https://ipv4.icanhazip.com",
    "https://api.ipify.org",
    "https://ipinfo.io/ip",
)


# ======================= 地址 =======================

def _is_ipv4(s: str) -> bool:
    p = s.split(".")
    if len(p) != 4:
        return False
    try:
        return all(0 <= int(x) <= 255 for x in p)
    except ValueError:
        return False


def pick_ip(text: str) -> str | None:
    """有的服务返回纯 IP，有的返回整段 HTML，挑第一个像 IPv4 的串。"""
    if not text:
        return None
    s = text.strip()
    if _is_ipv4(s):
        return s
    for m in re.finditer(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", s):
        ip = m.group(1)
        if _is_ipv4(ip) and not ip.startswith(("127.", "0.")):
            return ip
    return None


def is_cgnat(ip: str | None) -> bool:
    """100.64.0.0/10：运营商级 NAT，这种地址再怎么映射也到不了公网。"""
    if not ip or not _is_ipv4(ip):
        return False
    a, b = (int(x) for x in ip.split(".")[:2])
    return a == 100 and 64 <= b <= 127


def public_ipv4(timeout: float = 4.0) -> str | None:
    for url in IP_SOURCES:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                ip = pick_ip(r.read().decode("utf-8", "replace"))
            if ip:
                return ip
        except Exception:  # noqa: BLE001
            continue
    return None


def outbound_ipv6() -> str | None:
    """有 IPv6 出网能力才拿得到地址——这比「网卡上有 v6」更接近「别人能不能连」。"""
    for target in ("2400:3200::1", "2400:3200:baba::1", "2001:4860:4860::8888"):
        try:
            s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
            try:
                s.connect((target, 53))
                ip = s.getsockname()[0]
            finally:
                s.close()
            ip = (ip or "").split("%")[0]
            if ip and not ip.lower().startswith(("fe80", "::1")):
                return ip
        except OSError:
            continue
    return None


def local_ipv4() -> str:
    """默认出口那张网卡的地址（不真的发包）。"""
    best = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("223.5.5.5", 53))
            best = s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        pass
    if best and not best.startswith("127."):
        return best
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(("127.", "169.254.")):
                return ip
    except OSError:
        pass
    return best or "127.0.0.1"


def wan_addrs() -> dict:
    """给界面用：内网地址、公网 v6、以及每条地址该用在哪。"""
    items: list[dict] = []
    lan4 = local_ipv4()
    if lan4 and not lan4.startswith("127."):
        site = (lan4.startswith("192.168.") or lan4.startswith("10.")
                or re.match(r"^172\.(1[6-9]|2\d|3[01])\.", lan4))
        items.append({
            "addr": lan4, "kind": "lan4" if site else "wan4", "v6": False,
            "note": "只有同一个局域网能连" if site else "外网能连",
        })

    wan6 = outbound_ipv6()
    if wan6:
        items.insert(0, {"addr": wan6, "kind": "wan6", "v6": True,
                         "note": "外网能连，不限网络"})

    # 系统里其它 v6（链路本地之类）不列，列了只会让人挑错地址
    return {
        "lan4": lan4, "wan6": wan6 or "", "has_wan6": bool(wan6),
        "addrs": items,
        "ipv4_public": "",   # 由调用方按需再查，避免每次都打外网
    }


def share_text(addr: str, port: int, edition: str = "java", note: str = "") -> str:
    host = f"[{addr}]" if ":" in addr else addr
    lines = [
        f"Minecraft {'基岩版' if edition == 'bedrock' else 'Java 版'} 加入方式",
        f"地址：{host}",
        f"端口：{port}",
    ]
    if note:
        lines.append(note)
    lines.append("游戏里「多人游戏 / 服务器」→ 添加服务器，地址和端口分开填。")
    return "\n".join(lines)


# ======================= 端口 =======================

def _tcp_busy(port: int) -> bool:
    # 先试连自己：服务端监听 0.0.0.0 时 127.0.0.1 一定连得上，比 bind 判断更可靠
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.35):
            return True
    except OSError:
        pass
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("", port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def _udp_busy(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("", port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def listening(ports: list[int]) -> dict:
    out: dict[str, dict] = {}
    for p in ports:
        if not (0 < int(p) < 65536):
            continue
        out[str(p)] = {"tcp": _tcp_busy(int(p)), "udp": _udp_busy(int(p))}
    return out


# ======================= 反连测试 =======================

def probe(host: str, port: int, kind: str = "", timeout: float = 3.0) -> dict:
    h = (host or "").strip()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if not h:
        return {"ok": False, "error": "地址是空的"}
    try:
        port = int(port)
    except (TypeError, ValueError):
        return {"ok": False, "error": "端口不对"}
    if not (0 < port < 65536):
        return {"ok": False, "error": "端口不对，应该是 1~65535"}

    bedrock = kind == "bedrock" or (not kind and port == 19132)
    try:
        return _ping_bedrock(h, port, timeout) if bedrock else _tcp_probe(h, port, timeout)
    except socket.gaierror:
        return {"ok": False, "error": "解析不了这个地址，检查有没有打错"}


def _ping_bedrock(host: str, port: int, timeout: float) -> dict:
    t0 = time.time()
    s = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET,
                      socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        now = int(time.time() * 1000)
        pkt = b"\x01" + struct.pack(">q", now) + RAKNET_MAGIC + struct.pack(">q", 1)
        s.sendto(pkt, (host, port))
        deadline = time.time() + timeout
        while time.time() < deadline:
            data, _ = s.recvfrom(2048)
            if len(data) < 35 or data[0] != 0x1C:
                continue
            n = struct.unpack(">H", data[33:35])[0]
            payload = data[35:35 + n].decode("utf-8", "replace")
            parts = payload.split(";")
            return {
                "ok": True, "type": "bedrock",
                "ms": int((time.time() - t0) * 1000),
                "motd": parts[1] if len(parts) > 1 else "基岩版世界",
                "version": parts[3] if len(parts) > 3 else "",
                "players": parts[4] if len(parts) > 4 else "?",
                "max": parts[5] if len(parts) > 5 else "?",
            }
        return {"ok": False, "error": "没有回音。端口没开、地址不对，或者这是 Java 版（按端口测）"}
    finally:
        s.close()


def _tcp_probe(host: str, port: int, timeout: float) -> dict:
    t0 = time.time()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"ok": True, "type": "tcp", "ms": int((time.time() - t0) * 1000)}
    except socket.timeout:
        return {"ok": False, "error": f"连接超时（{timeout:.0f} 秒）。地址不通，或者对端防火墙挡住了"}
    except ConnectionRefusedError:
        return {"ok": False, "error": "端口开着但没人接（Connection refused）。那个世界/服务端可能已经关了"}
    except OSError as e:
        msg = str(e)
        if "unreachable" in msg.lower() or "10065" in msg or "113" in msg:
            return {"ok": False, "error": "网络不可达。可能这台机器没有 IPv6，而对方给的是 IPv6 地址"}
        return {"ok": False, "error": f"连不上：{msg}"}


# ======================= UPnP 开端口 =======================

class UpnpError(Exception):
    def __init__(self, code: int, detail: str = ""):
        super().__init__(f"SOAP {code} {detail}")
        self.code = code
        self.detail = detail


def _ssdp_locations(timeout: float = 2.0) -> list[tuple[str, str]]:
    """发 M-SEARCH，收集回复的 (LOCATION, ST/USN)。

    只收单播回复，不需要加入组播组——这样 Windows / Linux / macOS 行为一致，
    也不用担心防火墙拦组播订阅。ST 用来判断回话的到底是不是网关：
    局域网里的 NAS、摄像头、智能音箱也会答 ssdp:all，拿它们当路由器只会白跑一趟。
    """
    targets = (
        "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
        "urn:schemas-upnp-org:service:WANIPConnection:1",
        "urn:schemas-upnp-org:service:WANPPPConnection:1",
        "upnp:rootdevice",
        "ssdp:all",
    )
    seen: list[tuple[str, str]] = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.settimeout(0.6)
        s.bind(("", 0))
        for st in targets:
            req = ("M-SEARCH * HTTP/1.1\r\n"
                   f"HOST: {SSDP_ADDR[0]}:{SSDP_ADDR[1]}\r\n"
                   'MAN: "ssdp:discover"\r\nMX: 2\r\n'
                   f"ST: {st}\r\n\r\n").encode()
            for _ in range(2):
                try:
                    s.sendto(req, SSDP_ADDR)
                except OSError:
                    break
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, _ = s.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            loc, tag = "", ""
            for line in data.decode("utf-8", "replace").splitlines():
                k, _, v = line.partition(":")
                kl = k.strip().lower()
                if kl == "location":
                    loc = v.strip()
                elif kl in ("st", "usn"):
                    tag += " " + v.strip()
            if loc and (loc, tag) not in seen:
                seen.append((loc, tag))
    finally:
        s.close()

    # 认得出是网关的排前面，其余留着当后手
    def rank(item: tuple[str, str]) -> int:
        tag = item[1].lower()
        return 0 if ("internetgatewaydevice" in tag or "wanipconnection" in tag
                     or "wanpppconnection" in tag) else 1
    seen.sort(key=rank)
    return seen


def _gateway_candidates() -> list[str]:
    """SSDP 不回话时的兜底：按最常见的家庭网段猜网关地址。

    不少光猫（尤其运营商送的那种）不响应 M-SEARCH，但描述文件是好用的，
    地址还常常就在 x.x.x.1 上。猜两个最保险的，试一下很便宜。
    """
    ip = local_ipv4()
    out: list[str] = []
    m = re.match(r"^(\d+\.\d+\.\d+)\.\d+$", ip or "")
    if m:
        base = m.group(1)
        out = [base + ".1", base + ".254"]
    return out


# 常见 IGD 描述文件位置（端口 49152~49155 是 UPnP 规范里的默认段）
_DESC_PATHS = (
    (49152, "/rootDesc.xml"),
    (5000, "/rootDesc.xml"),
    (49152, "/description.xml"),
    (80, "/rootDesc.xml"),
)


def _text(node) -> str:
    return (node.text or "").strip() if node is not None else ""


def _child(node, name: str):
    for c in list(node):
        if c.tag.split("}")[-1] == name:
            return c
    return None


def _parse_gateway(location: str, xml: str) -> dict | None:
    root = ET.fromstring(xml)
    friendly = ""
    for el in root.iter():
        if el.tag.split("}")[-1] == "friendlyName":
            friendly = _text(el)
            break
    base = ""
    for el in root.iter():
        if el.tag.split("}")[-1] == "URLBase":
            base = _text(el)
            break
    if not base:
        m = re.match(r"(https?://[^/]+)", location)
        base = m.group(1) if m else ""

    for svc in root.iter():
        if svc.tag.split("}")[-1] != "service":
            continue
        st = _text(_child(svc, "serviceType"))
        ctrl = _text(_child(svc, "controlURL"))
        if not st or not ctrl:
            continue
        if "WANIPConnection" in st or "WANPPPConnection" in st:
            if not ctrl.startswith("http"):
                ctrl = base.rstrip("/") + "/" + ctrl.lstrip("/")
            return {"host": location, "friendly": friendly, "control": ctrl, "service": st}
    return None


def _soap(control: str, service: str, action: str, inner: str = "", timeout: float = 6.0) -> str:
    body = ('<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{service}">{inner}</u:{action}>'
            "</s:Body></s:Envelope>").encode()
    m = re.match(r"https?://([^/:]+)(?::(\d+))?", control)
    if not m:
        raise UpnpError(0, "控制地址不对")
    host = m.group(1)
    port = int(m.group(2) or 80)
    path = control[m.end():] or "/"
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("POST", path, body=body, headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{service}#{action}"',
            "Connection": "close",
        })
        resp = conn.getresponse()
        text = resp.read().decode("utf-8", "replace")
        if resp.status >= 400:
            code = 0
            mt = re.search(r"<errorCode>(\d+)</errorCode>", text)
            if mt:
                code = int(mt.group(1))
            md = re.search(r"<errorDescription>([^<]*)</errorDescription>", text)
            raise UpnpError(code, md.group(1) if md else "")
        return text
    finally:
        conn.close()


def _find_gateway() -> tuple[dict | None, str]:
    """返回 (网关, 失败说明)。说明只在失败时有用，用来给用户一句能动手的话。"""
    notes: list[str] = []

    for loc, tag in _ssdp_locations():
        if not any(k in tag.lower() for k in
                   ("internetgatewaydevice", "wanipconnection", "wanpppconnection")):
            continue        # 局域网里的其它 UPnP 设备，不是网关
        try:
            req = urllib.request.Request(loc, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=4) as r:
                xml = r.read().decode("utf-8", "replace")
            gw = _parse_gateway(loc, xml)
            if gw:
                return gw, ""
            notes.append(f"{loc} 的说明里没有 WAN 连接服务")
        except urllib.error.HTTPError as e:
            notes.append(f"拿不到 {loc} 的描述文件（HTTP {e.code}）")
        except Exception as e:  # noqa: BLE001
            notes.append(f"{loc} 拉取失败：{e}")

    # 兜底尝试给个总预算：串行试 12 个地址，每个 1 秒超时，最坏 12 秒太久
    deadline = time.time() + 3.0
    for host in _gateway_candidates():
        for port, path in _DESC_PATHS:
            if time.time() > deadline:
                break
            url = f"http://{host}:{port}{path}"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=1.0) as r:
                    xml = r.read().decode("utf-8", "replace")
                gw = _parse_gateway(url, xml)
                if gw:
                    return gw, ""
            except Exception:  # noqa: BLE001
                continue

    if notes:
        return None, "；".join(notes[:2])
    return None, "局域网里没有任何设备响应 UPnP 搜索"


def upnp_open(port: int, local_ip: str = "") -> dict:
    """让路由器把外网 port 转到本机 port（TCP+UDP 都开，基岩和 Java 都覆盖）。"""
    port = int(port)
    ip = local_ip or local_ipv4()

    pub = public_ipv4()
    if pub and is_cgnat(pub):
        return {
            "ok": False, "stage": "cgnat", "public_ip": pub,
            "error": f"你的公网地址是 {pub}，属于运营商大内网（CGNAT）",
            "hint": "路由器自己拿到的也是这个共享地址，在路由器上开洞到不了公网。"
                    "改用 IPv6、虚拟局域网（Tailscale / ZeroTier），或者找运营商要公网 IP。",
        }

    gw, why = _find_gateway()
    if not gw:
        lead = f"搜索过程：{why}。" if why else ""
        return {
            "ok": False, "stage": "discover", "public_ip": pub or "", "detail": why,
            "error": "没找到能改端口转发的路由器",
            "hint": lead + "常见原因是路由器把 UPnP 关了，或者这台机器不在自家路由器后面"
                    "（校园网、公司网、手机热点都不行）。"
                    f"也可以进路由器后台手动把 {port}/TCP 和 {port}/UDP 转发到 {ip}。",
        }

    ext = ""
    try:
        r = _soap(gw["control"], gw["service"], "GetExternalIPAddress")
        mt = re.search(r"<NewExternalIPAddress>([^<]*)</NewExternalIPAddress>", r)
        ext = (mt.group(1) if mt else "").strip()
    except Exception:  # noqa: BLE001
        pass

    if ext and is_cgnat(ext):
        return {
            "ok": False, "stage": "cgnat", "public_ip": pub or ext, "external_ip": ext,
            "gateway": gw["friendly"] or gw["host"],
            "error": f"路由器拿到的也是运营商共享地址（{ext}），开洞到不了公网",
            "hint": "这是 CGNAT。用 IPv6，或者走 Tailscale 这类虚拟局域网。",
        }

    err = ""
    for proto in ("UDP", "TCP"):
        # 先删再建：不少路由器对同一端口重复添加直接报 718
        try:
            _soap(gw["control"], gw["service"], "DeletePortMapping",
                  "<NewRemoteHost></NewRemoteHost>"
                  f"<NewExternalPort>{port}</NewExternalPort>"
                  f"<NewProtocol>{proto}</NewProtocol>")
        except Exception:  # noqa: BLE001
            pass
        try:
            _soap(gw["control"], gw["service"], "AddPortMapping",
                  "<NewRemoteHost></NewRemoteHost>"
                  f"<NewExternalPort>{port}</NewExternalPort>"
                  f"<NewProtocol>{proto}</NewProtocol>"
                  f"<NewInternalPort>{port}</NewInternalPort>"
                  f"<NewInternalClient>{ip}</NewInternalClient>"
                  "<NewEnabled>1</NewEnabled>"
                  "<NewPortMappingDescription>MCLite</NewPortMappingDescription>"
                  "<NewLeaseDuration>0</NewLeaseDuration>")
        except UpnpError as e:
            if e.code in (718, 725):      # 端口已有规则 / 只支持永久租期
                continue
            if e.code == 606:
                err = err or "路由器不允许这个应用改端口转发（606）"
            elif e.code == 501:
                err = err or "路由器拒绝了这条规则（501 ActionFailed）"
            else:
                err = err or f"路由器返回错误 {e.code}" + (f"：{e.detail}" if e.detail else "")
        except Exception as e:  # noqa: BLE001
            err = err or f"和路由器通讯失败：{e}"

    if err:
        return {"ok": False, "stage": "map", "error": err, "gateway": gw["friendly"],
                "hint": f"路由器拒绝了这条映射。有些型号要关掉「UPnP 仅限管理」，"
                        f"或者直接在后台手动把 {port} 转发到 {ip}。"}

    shown = ext or pub or ""
    return {
        "ok": True, "stage": "done", "port": port,
        "addr": shown, "external_ip": ext, "public_ip": pub or "",
        "gateway": gw["friendly"] or gw["host"], "internal_ip": ip,
        "note": f"已经在路由器上建好 {port}/TCP+UDP 的转发，路由器重启前一直有效（没设租期）。",
    }


def upnp_close(port: int) -> dict:
    gw, _why = _find_gateway()
    if not gw:
        return {"ok": False, "error": "没找到路由器"}
    for proto in ("UDP", "TCP"):
        try:
            _soap(gw["control"], gw["service"], "DeletePortMapping",
                  "<NewRemoteHost></NewRemoteHost>"
                  f"<NewExternalPort>{int(port)}</NewExternalPort>"
                  f"<NewProtocol>{proto}</NewProtocol>")
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True}


# ======================= 汇总（给 /api/wan/info 一次拿全） =======================

def info(check_public: bool = True) -> dict:
    data = wan_addrs()
    pub = public_ipv4() if check_public else None
    data["public_v4"] = pub or ""
    data["cgnat"] = bool(pub and is_cgnat(pub))
    return data
