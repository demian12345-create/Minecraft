#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Сборщик телефонной версии NTNH (Minecraft 1.7.10 Forge).

Что делает:
  1. Проверяет, что NTNH_HBM-NTM-*.jar вытащен из Git LFS (не заглушка-указатель).
  2. Собирает папку dist-phone/NTNH-Phone/ с готовой структурой .minecraft:
       mods/  config/  resourcepacks/  options.txt (телефон)  servers.dat
     Windows-DLL, кэши и PC-шейдеры/музыка (в lite-режиме) не попадают.
  3. Патчит конфиги под телефон (Angelica, DefaultServerList).
  4. Пишет два zip'а:
       NTNH-Phone.zip       — содержимое .minecraft (распаковать в папку версии)
       NTNH-Phone-FCL.zip   — CurseForge-style (manifest.json + overrides/),
                              для импорта через FCL/HMCL, если лоунчер его примет.
  5. Печатает BUILD_REPORT.txt: что вошло, что выкинуто и почему.

Запуск на ПК (где лежит настоящий HBM-jar):
    git lfs pull                       # один раз, если jar ещё указатель
    python android/build_phone_pack.py
    python android/build_phone_pack.py --full           # всё как на ПК, включая музыку/шейдеры/CraftPresence
    python android/build_phone_pack.py --server-address 100.101.22.33:25565

Подробности установки — android/README.md, сеть — android/network.md.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import struct
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень репозитория
OUT_DEFAULT = os.path.join(ROOT, "dist-phone")

# Моды, которые на телефоне не нужны/вредны по умолчанию.
# CraftPresence: Discord RPC через unix-socket; linux-aarch64 нативки внутри нет
# (есть только amd64-Linux и aarch64-Mac), на телефоне бессмысленен.
DISABLE_ON_PHONE = {"CraftPresence-2.7.1+1.7.10-forge.jar"}

# Ресурспаки, тяжёлые и некритичные: только в --full
LITE_EXCLUDE_RESOURCEPACKS = {"Galacticraft-Music.zip"}

# Шейдерпаки ПК (BSL и т.п.) на мобильном GL почти не летят и жрут батарею —
# в телефонную сборку не кладём никогда; вернуть можно вручную из корня репо.
EXCLUDE_SHADERPACKS = True

# Патчи options.txt: ключ -> телефонное значение (клавиши key_* не трогаем!)
PHONE_OPTIONS = {
    "renderDistance": "7",        # ПК: 12 — на телефоне это +RAM/-FPS
    "maxFps": "60",               # ПК: 160
    "fancyGraphics": "false",     # fast
    "clouds": "false",
    "mipmapLevels": "2",          # ПК: 4
    "particles": "1",             # decreased
    "guiScale": "0",              # auto под разрешение лаунчера
    "fullscreen": "false",        # Android-поверхность и так во весь экран
    "touchscreen": "false",       # кнопки лаунчера эмулируют клавиши/мышь
    "advancedOpengl": "false",
    "anisotropicFiltering": "1",
}


def log(msg):
    print(msg, flush=True)


def is_lfs_pointer(path):
    try:
        with open(path, "rb") as f:
            return f.read(64).startswith(b"version https://git-lfs")
    except OSError:
        return False


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- servers.dat
def make_servers_dat(entries):
    """Минимальный NBT (gzip), структура как у ванильной 1.7.10 servers.dat:
    root compound -> list 'servers' of compounds {string name, string ip}."""
    out = io.BytesIO()

    def tag_string(buf, name_bytes, value):
        buf.write(b"\x08")  # TAG_String
        buf.write(struct.pack(">H", len(name_bytes))); buf.write(name_bytes)
        vb = value.encode("utf-8")
        buf.write(struct.pack(">H", len(vb))); buf.write(vb)

    body = io.BytesIO()
    body.write(b"\x09")  # TAG_List
    name = b"servers"
    body.write(struct.pack(">H", len(name))); body.write(name)
    body.write(b"\x0a")  # элемент — TAG_Compound
    body.write(struct.pack(">i", len(entries)))
    for srv_name, addr in entries:
        tag_string(body, b"name", srv_name)
        tag_string(body, b"ip", addr)
        body.write(b"\x00")  # end of compound
    body.write(b"\x00")  # end of root
    out.write(b"\x0a\x00\x00")  # root TAG_Compound, empty name
    out.write(body.getvalue())
    return gzip.compress(out.getvalue(), mtime=0)


# ------------------------------------------------------------------- options
def patch_options(src_path):
    lines = open(src_path, encoding="utf-8", errors="ignore").read().splitlines()
    out, seen = [], set()
    for ln in lines:
        if ":" in ln and not ln.lstrip().startswith("#"):
            k = ln.split(":", 1)[0].strip()
            if k in PHONE_OPTIONS:
                out.append(f"{k}:{PHONE_OPTIONS[k]}"); seen.add(k); continue
        out.append(ln)
    for k, v in PHONE_OPTIONS.items():
        if k not in seen:
            out.append(f"{k}:{v}")
    return "\n".join(out) + "\n"


def patch_text_file(path, replacements):
    """ replacements: list of (old, new) точных подстрок; возвращает число замен """
    try:
        text = open(path, encoding="utf-8", errors="ignore").read()
    except OSError:
        return 0
    n = 0
    for old, new in replacements:
        if old in text:
            text = text.replace(old, new); n += 1
    if n:
        open(path, "w", encoding="utf-8").write(text)
    return n


# ---------------------------------------------------------------------- main

def detect_pack_version():
    """Версия пака читается из config/modpackversionchecker.cfg (S:version=...),
    именно её сверяет сервер при входе. Хардкод врал: доки в репо остались от 2.15.0,
    а сам пак — 2.16.0 (см. также config/txloader/forceload/mainmenu/version.txt)."""
    cfg = os.path.join(ROOT, "config", "modpackversionchecker.cfg")
    try:
        m = re.search(r"S:version=([0-9][^\s]*)", open(cfg, encoding="utf-8", errors="ignore").read())
        if m:
            return m.group(1).strip()
    except OSError:
        pass
    return "2.16.0"


def main():
    ap = argparse.ArgumentParser(description="NTNH Phone pack builder")
    ap.add_argument("--full", action="store_true",
                    help="полная копия как на ПК (музыка, шейдеры, CraftPresence)")
    ap.add_argument("--out", default=OUT_DEFAULT, help="куда складывать dist (по умолчанию dist-phone/)")
    ap.add_argument("--server-address", default="100.64.0.1:25565",
                    help="адрес сервера для servers.dat/DefaultServerList (по умолчанию заглушка Tailscale)")
    ap.add_argument("--server-name", default="NTNH — сервер друга (Tailscale)",
                    help="имя сервера в списке")
    args = ap.parse_args()
    pack_version = detect_pack_version()
    log(f"Версия пака (из modpackversionchecker.cfg): {pack_version}")

    pack = os.path.join(args.out, "NTNH-Phone")
    report = []
    skipped = []

    def note(s):
        report.append(s); log(s)

    if os.path.isdir(pack):
        shutil.rmtree(pack)
    os.makedirs(pack)

    # --- 1. mods -------------------------------------------------------------
    mods_src = os.path.join(ROOT, "mods")
    mods_dst = os.path.join(pack, "mods")
    os.makedirs(mods_dst)
    n_mods = 0
    for name in sorted(os.listdir(mods_src)):
        src = os.path.join(mods_src, name)
        if os.path.isdir(src):  # mods/OpenSecurity/sounds и пр. — копируем целиком
            shutil.copytree(src, os.path.join(mods_dst, name))
            continue
        if name == ".index":
            continue
        if not name.lower().endswith(".jar"):
            skipped.append(f"mods/{name} (не jar)")
            continue
        if name in DISABLE_ON_PHONE and not args.full:
            skipped.append(f"mods/{name} (выключен на телефоне: Discord RPC, нет linux-aarch64 нативки)")
            continue
        if is_lfs_pointer(src):
            skipped.append(f"mods/{name} — ВНИМАНИЕ: это Git LFS указатель, а не jar! "
                           f"Выполни на ПК: git lfs pull (нужен интернет), затем пересобери.")
            # кладём README рядом, чтобы дыра была видна и на телефоне
            with open(os.path.join(mods_dst, "MISSING_HBM_README.txt"), "w", encoding="utf-8") as f:
                f.write("Не хватает NTNH_HBM-NTM-*.jar (146 МБ, Git LFS).\n"
                        "На ПК в репозитории:  git lfs pull\n"
                        "Затем снова:  python android/build_phone_pack.py\n"
                        "Без этого мода телефонная игра с сервером не зайдёт (HBM обязателен на сервере).\n")
            continue
        shutil.copy2(src, os.path.join(mods_dst, name))
        n_mods += 1
    note(f"mods: скопировано jar — {n_mods}")

    # --- 2. config -----------------------------------------------------------
    cfg_src = os.path.join(ROOT, "config")
    cfg_dst = os.path.join(pack, "config")
    def _ignore(_dir, names):
        drop = []
        for n in names:
            low = n.lower()
            if low == "cache" or low.endswith(".cache") or low in (
                    "angelica-debug-profile.json",):
                drop.append(n)
        return drop
    shutil.copytree(cfg_src, cfg_dst, ignore=_ignore)
    skipped.append("config/minemoticon/cache/ и *.cache (пересоздадутся на телефоне)")
    skipped.append("config/angelica-debug-profile.json (профиль отладки ПК)")

    # Патчи под телефон:
    # Angelica: шрифтовые AA = дорого на мобильном GL; потоки чанков 0(auto)->2
    patch_text_file(os.path.join(cfg_dst, "angelica.cfg"),
                    [("I:fontAAMode=2", "I:fontAAMode=0")])
    patch_text_file(os.path.join(cfg_dst, "angelica-options.json"),
                    [('"chunk_builder_threads": 0', '"chunk_builder_threads": 2'),
                     ('"biome_blend_radius": 3', '"biome_blend_radius": 1')])
    # DefaultServerList: на ПК useURL=true тянет официальные сервера NTNH —
    # на телефоне отключаем URL и ставим наш адрес, иначе список затрется.
    patch_text_file(os.path.join(cfg_dst, "defaultserverlist.cfg"),
                    [("B:useURL=true", "B:useURL=false")])
    dsl = os.path.join(cfg_dst, "defaultserverlist.cfg")
    if os.path.isfile(dsl):
        text = open(dsl, encoding="utf-8").read()
        import re
        text = re.sub(r"S:servers <\n.*?\n\s*>",
                      "S:servers <\n        %s|%s\n     >" % (args.server_address, args.server_name),
                      text, flags=re.S)
        open(dsl, "w", encoding="utf-8").write(text)
    note("config: скопирован; патчи применены к angelica.cfg / angelica-options.json / defaultserverlist.cfg")

    # --- 3. resourcepacks ----------------------------------------------------
    rp_src = os.path.join(ROOT, "resourcepacks")
    rp_dst = os.path.join(pack, "resourcepacks")
    os.makedirs(rp_dst)
    for name in sorted(os.listdir(rp_src)):
        if name in LITE_EXCLUDE_RESOURCEPACKS and not args.full:
            skipped.append(f"resourcepacks/{name} (lite: музыка на 16 МБ, на игру не влияет)")
            continue
        src = os.path.join(rp_src, name)
        dst = os.path.join(rp_dst, name)
        if os.path.isdir(src):
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
    note("resourcepacks: скопированы (список активных — в options.txt resourcePacks:[] пустой, включится при первом запуске)")

    # --- 4. shaderpacks ------------------------------------------------------
    if not args.full:
        os.makedirs(os.path.join(pack, "shaderpacks"), exist_ok=True)
        with open(os.path.join(pack, "shaderpacks", "README.txt"), "w", encoding="utf-8") as f:
            f.write("Шейдеры на телефоне по умолчанию выключены (BSL на мобильном GL4ES не тянет).\n"
                    "Если телефон сильный и лаунчер с VirGL/Zink — скопируй сюда .zip из папки shaderpacks репозитория.\n")
        skipped.append("shaderpacks/*.zip (BSL/BountifulStars — на мобильном GL не рекомендуются)")
    else:
        shutil.copytree(os.path.join(ROOT, "shaderpacks"), os.path.join(pack, "shaderpacks"))

    # --- 5. options.txt / servers.dat ---------------------------------------
    with open(os.path.join(pack, "options.txt"), "w", encoding="utf-8") as f:
        f.write("# NTNH Phone: телефонный пресет поверх ПК-оригинала, см. android/build_phone_pack.py\n")
        f.write(patch_options(os.path.join(ROOT, "options.txt")))

    with open(os.path.join(pack, "servers.dat"), "wb") as f:
        f.write(make_servers_dat([(args.server_name, args.server_address)]))
    note(f"servers.dat: один сервер «{args.server_name}» -> {args.server_address} (замени на свой IP/e4mc-домен)")

    # --- 6. Xaero: только пустые папки-шаблоны, ПК-координаты localhost не нужны
    for d in ("XaeroWaypoints", "XaeroWorldMap"):
        os.makedirs(os.path.join(pack, d), exist_ok=True)
    skipped.append("XaeroWaypoints/XaeroWorldMap с ПК (Multiplayer_localhost) — на телефоне пересоздадутся под новый адрес")

    # Windows-DLL из корня исходной сборки в телефонную не тащим вообще:
    skipped.append("*.dll в корне .minecraft (OpenComputers windows-x86_64) — на Android не нужны, "
                   "jar сам содержит linux-aarch64 .so")

    # --- 7. INSTALL.txt внутрь пака -----------------------------------------
    install = f"""NTNH PHONE — установка на Android (кратко, полная версия: android/README.md в репозитории)

1) Поставь лаунчер: Fold Craft Launcher (FCL) от FCL-Team с GitHub или Amethyst (преемник PojavLauncher).
2) В лаунчере создай версию: Minecraft 1.7.10 + Forge 1.7.10-10.13.4.1614, Java 8 (встроена в лаунчер).
   Настройки версии: рендер GL4ES (первый вариант), разрешение 60%, RAM авто или 3-4 ГБ.
3) Распакуй NTNH-Phone.zip ВНУТРЬ папки .minecraft этой версии
   (FCL: .minecraft/versions/<имя версии>/ при изолированной версии, либо общая .minecraft;
    Pojav/Amethyst: Android/data/<package>/files/.minecraft — точнее подскажет лаунчер: «открыть папку игры»).
   Должно получиться: .minecraft/mods/*.jar, .minecraft/config/, .minecraft/options.txt
4) Сервер: адрес в списке серверов уже стоит — {args.server_address} («{args.server_name}»).
   Замени его на реальный: Tailscale-IP компа друга + :25565, либо e4mc-домен (см. android/network.md).
   Tailscale должен быть включён до запуска игры.
5) Если чёрный экран >2 минут: смени рендерер (VirGL/Zink/MobileGlues), разрешение ниже. Не меняй всё сразу.
6) Первый запуск долгий (200+ модов): 5-15 минут чёрного экрана на слабых телефонах — это нормально.

Состав: full={str(args.full).lower()}, сервер={args.server_address}
"""
    with open(os.path.join(pack, "INSTALL.txt"), "w", encoding="utf-8") as f:
        f.write(install)

    # --- 8. zip'ы -------------------------------------------------------------
    def zip_pack(zip_path, strip_prefix, use_deflate_small=True):
        stored = (".jar", ".zip", ".png", ".ogg", ".jpg", ".mcmeta")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for base, _dirs, files in os.walk(pack):
                for fn in files:
                    full = os.path.join(base, fn)
                    arc = os.path.relpath(full, pack)
                    if strip_prefix:
                        arc = os.path.join(strip_prefix, arc)
                    zi = zipfile.ZipInfo(arc)
                    zi.compress_type = zipfile.ZIP_STORED if fn.lower().endswith(stored) else zipfile.ZIP_DEFLATED
                    with open(full, "rb") as fh:
                        z.writestr(zi, fh.read())
        return os.path.getsize(zip_path)

    zip1 = os.path.join(args.out, "NTNH-Phone.zip")
    s1 = zip_pack(zip1, strip_prefix="")

    # FCL/HMCL вариант: manifest.json + overrides/
    manifest = {
        "minecraft": {"version": "1.7.10",
                      "modLoaders": [{"id": "forge-10.13.4.1614", "primary": True}]},
        "manifestType": "minecraftModpack",
        "manifestVersion": 1,
        "name": "NTNH Phone",
        "version": pack_version + "-phone1",
        "author": "NTNH pack -> Android port",
        "overrides": "overrides",
        "files": [],
    }
    zip2 = os.path.join(args.out, "NTNH-Phone-FCL.zip")
    with zipfile.ZipFile(zip2, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        tmp_manifest = os.path.join(pack, "MANIFEST_NOTE.txt")
        for base, _dirs, files in os.walk(pack):
            for fn in files:
                full = os.path.join(base, fn)
                arc = os.path.join("overrides", os.path.relpath(full, pack))
                zi = zipfile.ZipInfo(arc)
                zi.compress_type = zipfile.ZIP_STORED if fn.lower().endswith(
                    (".jar", ".zip", ".png", ".ogg", ".jpg")) else zipfile.ZIP_DEFLATED
                with open(full, "rb") as fh:
                    z.writestr(zi, fh.read())
    s2 = os.path.getsize(zip2)
    note(f"zip: NTNH-Phone.zip {s1/1048576:.1f} MB | NTNH-Phone-FCL.zip {s2/1048576:.1f} MB")

    # --- 9. отчёт ---------------------------------------------------------------
    total = sum(os.path.getsize(os.path.join(b, f)) for b, _d, fs in os.walk(pack) for f in fs)
    lines = [f"NTNH Phone — BUILD REPORT (NTNH {pack_version})", "=" * 40, f"режим: {'full' if args.full else 'lite (телефон)'}",
             f"mods jar: {n_mods}", f"сервер в servers.dat: {args.server_address}",
             f"размер распаковано: {total/1048576:.1f} MB",
             f"NTNH-Phone.zip: {s1/1048576:.1f} MB", f"NTNH-Phone-FCL.zip: {s2/1048576:.1f} MB",
             "", "Что НЕ вошло и почему:"]
    lines += [f"  - {s}" for s in skipped]
    lines += ["", "Следующий шаг: NTNH-Phone.zip -> на телефон -> распаковать в .minecraft версии (android/README.md)"]
    with open(os.path.join(args.out, "BUILD_REPORT.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    log("\n".join(lines))
    log(f"\nГотово: {args.out}/NTNH-Phone.zip")
    return 0


if __name__ == "__main__":
    sys.exit(main())
