"""局域网联机发现：Java 版多播广播 + 基岩版 RakNet 探测。

Java 版开「对局域网开放」后会向 224.0.2.60:4445 多播一条
`[MOTD]...[/MOTD][AD]端口[/AD]` 消息；基岩版则监听 UDP 19132，
用 RakNet Unconnected Ping 就能拿到房间名、人数与版本。
"""
from __future__ import annotations

import json
import socket
import struct
import threading
import time

JAVA_MULTICAST_GROUP = "224.0.2.60"
JAVA_MULTICAST_PORT = 4445
BEDROCK_DEFAULT_PORT = 19132
JAVA_DEFAULT_PORT = 25565

RAKNET_MAGIC = bytes.fromhex("00ffff00fefefefefdfdfdfd12345678")


# ---------------- 通用工具 ----------------

def local_ips() -> list[dict]:
    """列出本机所有 IPv4 地址（局域网优先）。"""
    ips: list[dict] = []
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ip = info[4][0]
            if ip not in [x["ip"] for x in ips]:
                ips.append({"ip": ip, "loopback": ip.startswith("127.")})
    except OSError:
        pass

    # UDP 连外部地址（不会真的发包）可拿到默认出口网卡地址。
    # 这个地址才是「别人该填的那个」——虚拟机网卡、Docker、Hyper-V 也可能有 172.x，
    # 光按网段排序会挑中它们，发给朋友就是连不上。
    primary = ""
    for probe in ("8.8.8.8", "223.5.5.5"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((probe, 53))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                primary = primary or ip
            if ip and ip not in [x["ip"] for x in ips]:
                ips.append({"ip": ip, "loopback": False})
        except OSError:
            pass
        finally:
            s.close()

    # 去掉回环 / 链路本地；默认出口网卡排第一，其余局域网地址随后
    real = [x for x in ips if not x["loopback"] and not x["ip"].startswith("169.254.")]
    real.sort(key=lambda x: (x["ip"] != primary,
                             not (x["ip"].startswith("192.168.")
                                  or x["ip"].startswith("10.")
                                  or x["ip"].startswith("172.")),
                             x["ip"]))
    return real or ips


def primary_ip() -> str:
    ips = local_ips()
    return ips[0]["ip"] if ips else "127.0.0.1"


# ---------------- Java 版：服务器列表 ping ----------------

def _write_varint(value: int) -> bytes:
    out = b""
    value &= 0xFFFFFFFF
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out += bytes((b | 0x80,))
        else:
            out += bytes((b,))
            return out


def _read_varint(sock: socket.socket) -> int:
    num = 0
    for i in range(5):
        chunk = sock.recv(1)
        if not chunk:
            raise OSError("连接提前关闭")
        b = chunk[0]
        num |= (b & 0x7F) << (7 * i)
        if not b & 0x80:
            return num
    raise OSError("VarInt 过长")


def _flatten_chat(node) -> str:
    """把聊天组件（含 extra 数组）拼成纯文本。"""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    text = str(node.get("text", ""))
    for child in node.get("extra") or []:
        text += _flatten_chat(child)
    return text


def ping_java(host: str, port: int, timeout: float = 2.0) -> dict | None:
    """Server List Ping，返回 {motd, version, players, max, ping}。"""
    started = time.time()
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.settimeout(timeout)
            host_b = host.encode("utf-8")
            payload = (b"\x00" + _write_varint(767) + _write_varint(len(host_b)) + host_b
                       + struct.pack(">H", port) + _write_varint(1))
            s.sendall(_write_varint(len(payload)) + payload)
            s.sendall(_write_varint(1) + b"\x00")

            _read_varint(s)          # 包长度
            _read_varint(s)          # 包 ID
            length = _read_varint(s)
            buf = b""
            while len(buf) < length:
                chunk = s.recv(length - len(buf))
                if not chunk:
                    break
                buf += chunk
            data = json.loads(buf.decode("utf-8", "replace"))
        desc = data.get("description", "")
        if isinstance(desc, dict):
            desc = _flatten_chat(desc)
        return {
            "motd": str(desc).strip() or "Minecraft 服务器",
            "version": (data.get("version") or {}).get("name", ""),
            "players": (data.get("players") or {}).get("online", 0),
            "max": (data.get("players") or {}).get("max", 0),
            "icon": bool((data.get("favicon") or "").startswith("data:image")),
            "ping": int((time.time() - started) * 1000),
        }
    except (OSError, ValueError, json.JSONDecodeError):
        return None


# ---------------- Java 版：局域网多播监听 ----------------

def listen_java_lan(duration: float = 3.0) -> list[dict]:
    """监听 224.0.2.60:4445，收集局域网内开放的世界。"""
    found: dict[tuple[str, int], dict] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except (AttributeError, OSError):
            pass
        sock.bind(("", JAVA_MULTICAST_PORT))
        mreq = struct.pack("4sl", socket.inet_aton(JAVA_MULTICAST_GROUP), socket.INADDR_ANY)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        sock.settimeout(0.4)

        deadline = time.time() + duration
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            text = data.decode("utf-8", "replace")
            if "[MOTD]" not in text:
                continue
            motd = text.split("[MOTD]", 1)[1].split("[/MOTD]", 1)[0]
            port = JAVA_DEFAULT_PORT
            if "[AD]" in text:
                try:
                    port = int(text.split("[AD]", 1)[1].split("[/AD]", 1)[0])
                except ValueError:
                    pass
            found[(addr[0], port)] = {
                "host": addr[0], "port": port, "motd": motd,
                "source": "lan-multicast",
            }
    except OSError:
        pass
    finally:
        sock.close()
    return list(found.values())


# ---------------- 基岩版：RakNet Unconnected Ping ----------------

def ping_bedrock(host: str, port: int = BEDROCK_DEFAULT_PORT,
                 timeout: float = 1.2) -> dict | None:
    """发送 RakNet unconnected ping，解析 unconnected pong 里的房间信息。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        guid = struct.pack(">Q", int(time.time() * 1000) & 0x7FFFFFFFFFFFFFFF)
        packet = b"\x01" + struct.pack(">Q", int(time.time())) + RAKNET_MAGIC + guid
        sock.sendto(packet, (host, port))
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                return None
            if not data or data[0] != 0x1C:
                continue
            # id(1) + time(8) + guid(8) + magic(16) + len(2, BE) + payload
            if len(data) < 35:
                continue
            length = struct.unpack(">H", data[33:35])[0]
            payload = data[35:35 + length].decode("utf-8", "replace")
            parts = payload.split(";")
            return {
                "host": addr[0], "port": port,
                "motd": parts[1] if len(parts) > 1 else "基岩版世界",
                "version": parts[3] if len(parts) > 3 else "",
                "players": int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0,
                "max": int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0,
                "source": "bedrock-raknet",
            }
    except OSError:
        return None
    finally:
        sock.close()
    return None


# ---------------- 汇总扫描 ----------------

def _subnet_hosts(ip: str, limit: int = 0) -> list[str]:
    """根据本机地址推断同网段主机（只覆盖常见 /24）。"""
    parts = ip.split(".")
    if len(parts) != 4:
        return []
    base = ".".join(parts[:3])
    hosts = [f"{base}.{i}" for i in range(1, 255)]
    if limit:
        hosts = hosts[:limit]
    return hosts


def scan(duration: float = 3.0, deep: bool = True) -> dict:
    """扫描局域网内的 Java / 基岩版世界。

    deep=True 时还会对同网段扫描常见端口（较慢）。
    """
    java: list[dict] = []
    bedrock: list[dict] = []
    seen_j: set[tuple[str, int]] = set()
    seen_b: set[tuple[str, int]] = set()

    # 1) Java 多播广播
    for item in listen_java_lan(duration):
        key = (item["host"], item["port"])
        if key in seen_j:
            continue
        seen_j.add(key)
        info = ping_java(item["host"], item["port"])
        if info:
            item.update(info)
        item["edition"] = "java"
        java.append(item)

    # 2) 本机端口（自己开的服）
    for port in {JAVA_DEFAULT_PORT, 25565, 25566}:
        if ("127.0.0.1", port) in seen_j:
            continue
        info = ping_java("127.0.0.1", port, timeout=0.7)
        if info:
            seen_j.add(("127.0.0.1", port))
            java.append({"host": "127.0.0.1", "port": port, "edition": "java",
                         "source": "local", **info})

    b = ping_bedrock("127.0.0.1", BEDROCK_DEFAULT_PORT)
    if b:
        seen_b.add(("127.0.0.1", BEDROCK_DEFAULT_PORT))
        b["edition"] = "bedrock"
        bedrock.append(b)

    # 3) 同网段扫描（并发，避免卡界面）
    if deep:
        hosts = [x["ip"] for x in local_ips()][:1]
        targets = _subnet_hosts(hosts[0]) if hosts else []
        if targets:
            _sweep(targets, seen_j, seen_b, java, bedrock)

    java.sort(key=lambda x: (x["host"] != "127.0.0.1", x["host"]))
    bedrock.sort(key=lambda x: (x["host"] != "127.0.0.1", x["host"]))
    return {"java": java[:24], "bedrock": bedrock[:24], "scanned_at": int(time.time())}


def _sweep(hosts: list[str], seen_j: set, seen_b: set,
           java: list, bedrock: list) -> None:
    """并发扫描网段内的 Java(25565) 与基岩(19132)。"""
    lock = threading.Lock()

    def probe(host: str) -> None:
        info = ping_java(host, JAVA_DEFAULT_PORT, timeout=0.45)
        if info:
            with lock:
                if (host, JAVA_DEFAULT_PORT) not in seen_j:
                    seen_j.add((host, JAVA_DEFAULT_PORT))
                    java.append({"host": host, "port": JAVA_DEFAULT_PORT,
                                 "edition": "java", "source": "subnet", **info})
        b = ping_bedrock(host, BEDROCK_DEFAULT_PORT, timeout=0.35)
        if b:
            with lock:
                if (host, BEDROCK_DEFAULT_PORT) not in seen_b:
                    seen_b.add((host, BEDROCK_DEFAULT_PORT))
                    b["edition"] = "bedrock"
                    bedrock.append(b)

    threads = []
    for host in hosts:
        t = threading.Thread(target=probe, args=(host,), daemon=True)
        t.start()
        threads.append(t)
        if len(threads) >= 64:
            for t in threads:
                t.join(timeout=1.2)
            threads = []
    for t in threads:
        t.join(timeout=1.2)
