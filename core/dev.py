"""启动器内开发工作区：Fabric 模组 / 资源包 / 光影包 / 整合包。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from . import config, java as javamod, mods, net

TEXT_EXT = {".java", ".kt", ".gradle", ".properties", ".json", ".mcmeta", ".fsh",
            ".vsh", ".glsl", ".txt", ".md", ".yml", ".yaml", ".xml", ".toml", ".cfg", ".ini", ""}


def dev_root() -> Path:
    return config.game_dir() / "dev"


def _project_dir(project_id: str) -> Path:
    safe = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in (project_id or "project"))
    # 防止 "." / ".." 把工程目录指向 dev 根目录之外
    safe = safe.strip(".")
    if not safe:
        raise RuntimeError("非法的项目 ID")
    return dev_root() / safe


def _meta_path(d: Path) -> Path:
    return d / "project.json"


def _load_meta(d: Path) -> dict:
    try:
        return json.loads(_meta_path(d).read_text("utf-8"))
    except Exception:
        return {}


def list_projects() -> list[dict]:
    out = []
    root = dev_root()
    if not root.exists():
        return out
    for d in sorted(root.iterdir()):
        if not d.is_dir():
            continue
        meta = _load_meta(d)
        if not meta:
            continue
        meta["dir"] = str(d)
        meta["size"] = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        out.append(meta)
    return out


def _safe_inside(base: Path, rel: str) -> Path:
    p = (base / rel).resolve()
    if p != base.resolve() and base.resolve() not in p.parents:
        raise RuntimeError("路径越界")
    return p


def _fabric_versions(mc: str) -> dict:
    yarn = ""
    loader = ""
    try:
        data = net.get_json(f"https://meta.fabricmc.net/v2/versions/yarn/{mc}", timeout=15)
        if isinstance(data, list) and data:
            yarn = data[0].get("version", "")
    except Exception:
        pass
    try:
        data = net.get_json(f"https://meta.fabricmc.net/v2/versions/loader/{mc}", timeout=15)
        if isinstance(data, list) and data:
            loader = (data[0].get("loader") or {}).get("version", "")
    except Exception:
        pass
    api = ""
    try:
        vs = mods.project_versions("fabric-api", "fabric", mc)
        if vs:
            api = vs[0].get("number", "")
    except Exception:
        pass
    return {"yarn": yarn or "1.21.4+build.8", "loader": loader or "0.17.3",
            "api": api or "0.119.4+1.21.4"}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def create_project(kind: str, name: str, project_id: str, mc: str = "1.21.4",
                   author: str = "MCLite", version: str = "1.0.0") -> dict:
    kind = (kind or "").strip()
    if kind not in ("fabric", "resourcepack", "shaderpack", "modpack"):
        raise RuntimeError("不支持的项目类型")
    name = (name or "未命名项目").strip()
    pid = re.sub(r"[^0-9A-Za-z_-]+", "_", (project_id or name).strip())
    pid = pid.strip("_") or "project"
    if len(pid) > 40:
        pid = pid[:40]
    d = _project_dir(pid)
    if d.exists():
        raise RuntimeError("项目已存在，换个短名")
    d.mkdir(parents=True, exist_ok=True)
    meta = {"id": pid, "name": name, "kind": kind, "mc": mc, "author": author,
            "version": version, "createdAt": __import__("time").time()}

    if kind == "fabric":
        fv = _fabric_versions(mc)
        class_name = "".join(w.capitalize() for w in re.split(r"[^0-9A-Za-z]+", name) if w) or "McliteMod"
        if class_name[0].isdigit():
            class_name = "Mod" + class_name
        pkg = "com.example." + re.sub(r"[^0-9A-Za-z]", "", pid.lower())
        _write(d / "settings.gradle", """pluginManagement {
    repositories {
        maven { url 'https://maven.fabricmc.net/' }
        gradlePluginPortal()
    }
}
rootProject.name = '%s'
""" % pid)
        _write(d / "gradle.properties", f"""org.gradle.jvmargs=-Xmx2G
org.gradle.parallel=true
minecraft_version={mc}
yarn_mappings={fv['yarn']}
loader_version={fv['loader']}
fabric_version={fv['api']}
mod_version={version}
maven_group=com.example
archives_base_name={pid}
""")
        _write(d / "build.gradle", """plugins {
    id 'fabric-loom' version '1.9-SNAPSHOT'
}
version = project.mod_version
group = project.maven_group
base { archivesName = project.archives_base_name }
repositories { mavenCentral() }
dependencies {
    minecraft "com.mojang:minecraft:${project.minecraft_version}"
    mappings "net.fabricmc:yarn:${project.yarn_mappings}:v2"
    modImplementation "net.fabricmc:fabric-loader:${project.loader_version}"
    modImplementation "net.fabricmc.fabric-api:fabric-api:${project.fabric_version}"
}
processResources {
    inputs.property "version", project.version
    filesMatching("fabric.mod.json") { expand "version": project.version }
}
tasks.withType(JavaCompile).configureEach { it.options.release = 21 }
java { withSourcesJar() }
""")
        _write(d / "src/main/resources/fabric.mod.json", json.dumps({
            "schemaVersion": 1, "id": pid, "version": "${version}", "name": name,
            "description": "Created with MCLite Dev Studio", "authors": [author],
            "environment": "*", "entrypoints": {"main": [f"{pkg}.{class_name}"]},
            "depends": {
                "fabricloader": ">=0.15.0", "minecraft": f"~{mc}",
                "java": ">=21", "fabric-api": "*",
            },
        }, ensure_ascii=False, indent=2))
        _write(d / f"src/main/java/{pkg.replace('.', '/')}/{class_name}.java", f"""package {pkg};

import net.fabricmc.api.ModInitializer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public class {class_name} implements ModInitializer {{
    public static final String MOD_ID = "{pid}";
    public static final Logger LOGGER = LoggerFactory.getLogger(MOD_ID);

    @Override
    public void onInitialize() {{
        LOGGER.info("{{}} loaded");
    }}
}}
""")
        _write(d / f"src/main/resources/assets/{pid}/lang/en_us.json", json.dumps(
            {"itemGroup.example": name}, ensure_ascii=False, indent=2))
        # 复制 Gradle wrapper，项目可以直接 ./gradlew build
        wrapper = getattr(config, "RES", config.ROOT) / "tools" / "gradle-wrapper"
        if wrapper.exists():
            for n in ("gradlew", "gradlew.bat"):
                shutil.copy2(wrapper / n, d / n)
            (d / "gradle/wrapper").mkdir(parents=True, exist_ok=True)
            for n in ("gradle-wrapper.jar", "gradle-wrapper.properties"):
                shutil.copy2(wrapper / "gradle" / "wrapper" / n, d / "gradle/wrapper" / n)
        meta["package"] = pkg
        meta["mainClass"] = f"{pkg}.{class_name}"

    elif kind == "resourcepack":
        _write(d / "pack.mcmeta", json.dumps({"pack": {"pack_format": 46,
              "description": f"{name} - {version}"}}, ensure_ascii=False, indent=2))
        _write(d / f"assets/{pid}/lang/en_us.json", json.dumps(
            {"pack.name": name}, ensure_ascii=False, indent=2))
        _write(d / "README.txt", f"{name}\n作者：{author}\n版本：{version}\nMC {mc}\n")

    elif kind == "shaderpack":
        _write(d / "shaders/shaders.properties", "# Iris / OptiFine shader pack\n")
        _write(d / "shaders/final.fsh", """#version 120
uniform sampler2D colortex0;
void main() {
    vec3 c = texture2D(colortex0, gl_TexCoord[0].st).rgb;
    float g = dot(c, vec3(0.299, 0.587, 0.114));
    gl_FragColor = vec4(mix(c, vec3(g), 0.15), 1.0);
}
""")
        _write(d / "README.txt", f"{name}\n光影包模板\n作者：{author}\n版本：{version}\n")

    else:
        _write(d / ".minecraft/mods/README.txt", "把要带上的模组放进这个目录\n")
        _write(d / ".minecraft/config/README.txt", "把 config 配置放进这个目录\n")
        _write(d / "MCLite/pack.json", json.dumps({
            "format": "mclite-pack/1", "name": name, "version": version,
            "author": author, "description": "", "baseVersion": "", "mc": mc,
        }, ensure_ascii=False, indent=2))
        _write(d / "README.txt", f"{name}\n作者：{author}\n版本：{version}\nMC {mc}\n")

    meta["kind"] = kind
    _write(_meta_path(d), json.dumps(meta, ensure_ascii=False, indent=2))
    return {**meta, "dir": str(d)}


def _skip(rel: str) -> bool:
    p = rel.replace("\\", "/")
    return p == "project.json" or p.startswith("build/") or p.startswith(".gradle/") or p.startswith("run/")


def _zip_project(d: Path, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in d.rglob("*"):
            if f.is_file():
                rel = f.relative_to(d).as_posix()
                if _skip(rel):
                    continue
                z.write(f, rel)


def build_project(project_id: str) -> dict:
    d = _project_dir(project_id)
    meta = _load_meta(d)
    if not meta:
        raise RuntimeError("项目不存在")
    kind = meta.get("kind")
    if kind == "fabric":
        wrapper = d / ("gradlew.bat" if os.name == "nt" else "gradlew")
        env = os.environ.copy()
        jpath = ""
        try:
            jpath = javamod.pick_for(meta.get("mc") or "1.21.4", "")
        except Exception:
            jpath = ""
        if jpath:
            env["JAVA_HOME"] = str(Path(jpath).resolve().parent.parent)
        cmd = []
        gdir = os.environ.get("MCLITE_GRADLE_DIR", "")
        if gdir and (Path(gdir) / "bin" / ("gradle.bat" if os.name == "nt" else "gradle")).exists():
            cmd = [str(Path(gdir) / "bin" / ("gradle.bat" if os.name == "nt" else "gradle")), "build", "--no-daemon"]
        else:
            candidates = [config.ROOT.parent / "MCLitePojav" / "gradle-8.13"]
            candidates += sorted(Path.home().glob(".gradle/wrapper/dists/gradle-8.13-bin/*/gradle-8.13"))
            g = shutil.which("gradle")
            gb = Path(g) if g else None
            if gb is None:
                for c in candidates:
                    if (c / "bin" / ("gradle.bat" if os.name == "nt" else "gradle")).exists():
                        gb = c / "bin" / ("gradle.bat" if os.name == "nt" else "gradle")
                        break
            if gb is not None:
                cmd = [str(gb), "build", "--no-daemon"]
            elif wrapper.exists():
                cmd = [str(wrapper), "build"]
            else:
                raise RuntimeError("缺少 Gradle，请安装 Gradle 或设置 MCLITE_GRADLE_DIR")
        try:
            r = subprocess.run(cmd, cwd=str(d), env=env, capture_output=True, text=True,
                               timeout=600, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            raise RuntimeError("Gradle 构建超时（10 分钟），首次构建需要下载依赖")
        output = (r.stdout or "") + "\n" + (r.stderr or "")
        if r.returncode != 0:
            raise RuntimeError("构建失败：\n" + "\n".join(output.splitlines()[-30:]))
        jars = [p for p in (d / "build/libs").glob("*.jar") if "sources" not in p.name]
        if not jars:
            raise RuntimeError("构建完成但没有找到 jar")
        return {"ok": True, "output": output, "artifacts": [str(jars[0])],
                "kind": kind, "message": f"构建完成：{jars[0].name}"}
    out = d / "build" / f"{project_id}.zip"
    _zip_project(d, out)
    return {"ok": True, "output": "", "artifacts": [str(out)], "kind": kind,
            "message": f"已打包：{out.name}"}


def install_artifact(project_id: str, version_id: str = "") -> dict:
    d = _project_dir(project_id)
    meta = _load_meta(d)
    kind = meta.get("kind")
    if not kind:
        raise RuntimeError("项目不存在")
    build = build_project(project_id)
    art = Path(build["artifacts"][0])
    if kind == "fabric":
        vid = (version_id or "").strip() or str(config.load().get("last_version") or "")
        if not vid:
            raise RuntimeError("先选择一个已安装版本")
        dest = config.mods_dir(vid) / art.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(art, dest)
        return {"ok": True, "installed": str(dest), "message": f"已放进 {vid} 的 mods"}
    if kind == "resourcepack":
        dest = config.game_dir() / "resourcepacks" / art.name
    elif kind == "shaderpack":
        dest = config.game_dir() / "shaderpacks" / art.name
    else:
        dest = config.game_dir() / "custom-packs" / art.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(art, dest)
    return {"ok": True, "installed": str(dest), "message": f"已安装：{dest.name}"}


def list_files(project_id: str) -> dict:
    d = _project_dir(project_id)
    if not d.exists():
        raise RuntimeError("项目不存在")
    items = []
    for f in sorted(d.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(d).as_posix()
        if _skip(rel):
            continue
        items.append({"path": rel, "size": f.stat().st_size,
                      "text": f.suffix.lower() in TEXT_EXT})
    return {"files": items, "meta": _load_meta(d), "root": str(d)}


def read_file(project_id: str, rel: str) -> str:
    d = _project_dir(project_id)
    p = _safe_inside(d, rel)
    if not p.is_file():
        raise RuntimeError("文件不存在")
    if p.stat().st_size > 1024 * 1024:
        raise RuntimeError("文件太大，不能在线编辑")
    return p.read_text("utf-8", errors="replace")


def save_file(project_id: str, rel: str, content: str) -> None:
    d = _project_dir(project_id)
    p = _safe_inside(d, rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def delete_file(project_id: str, rel: str) -> None:
    d = _project_dir(project_id)
    p = _safe_inside(d, rel)
    if p.is_file():
        p.unlink()
