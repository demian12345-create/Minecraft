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
import tempfile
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
# Профили производительности телефона (--profile). balanced = "чуть легче и чуть быстрее"
# без потери картинки; performance = заметно легче (дальность 5, AO off, косметика off);
# maxfps = максимум FPS любой ценой (дальность 4, мипмапы off).
# Значения enum Angelica сверены с jar'ом GTNH_angelica-2.2.47 (TextureFilterMode,
# MultiDrawMode, BiomeBlendMode, MipmapGeneration, UploadStrategy) — выдумывать не стали.
_COMMON_OPTIONS = {
    "fancyGraphics": "false",     # fast
    "clouds": "false",
    "guiScale": "0",              # auto под разрешение лаунчера
    "fullscreen": "false",        # Android-поверхность и так во весь экран
    "touchscreen": "false",       # кнопки лаунчера эмулируют клавиши/мышь
    "advancedOpengl": "false",
    "anisotropicFiltering": "1",
    "bobView": "false",
}
PROFILES = {
    "balanced": {
        "options": {**_COMMON_OPTIONS,
                    "renderDistance": "6",   # ПК: 12, было в v1: 7
                    "maxFps": "120",          # потолок; на 60Гц экране просто не упираемся в лимит
                    "particles": "2",         # minimal (было decreased)
                    "mipmapLevels": "1",      # ПК: 4, было: 2 — меньше VRAM, быстрее фильтрация
                    "ao": "1"},               # fast AO вместо smooth
        "angelica": {  # angelica-options.json: секция -> ключ -> значение
            "quality": {"biome_blend_radius": 1, "biome_blend_mode": "FAST",
                        "texture_filter_mode": "WITHOUT_ANISOTROPY",
                        "mipmap_generation": "VANILLA"},
            "advanced": {"multi_draw_mode": "DIRECT",
                         "streaming_upload_strategy": "BUFFER_SUB_DATA"},
            "performance": {"chunk_builder_threads": 2,
                            "section_gated_tesr_culling": True}},
        "resolution": "60%",
    },
    "performance": {
        "options": {**_COMMON_OPTIONS,
                    "renderDistance": "5",
                    "maxFps": "260",          # unlimited
                    "particles": "2",
                    "mipmapLevels": "1",
                    "ao": "0"},               # AO off — самый дешёвый свет
        "angelica": {
            "quality": {"biome_blend_radius": 1, "biome_blend_mode": "FAST",
                        "texture_filter_mode": "NONE",
                        "mipmap_generation": "VANILLA"},
            "advanced": {"multi_draw_mode": "DIRECT",
                         "streaming_upload_strategy": "BUFFER_SUB_DATA"},
            "performance": {"chunk_builder_threads": 4,
                            "section_gated_tesr_culling": True},
            "reducer": {"unfocused_volume": 0, "minimized_volume": 0}},
        "resolution": "50%",
    },
    "maxfps": {
        "options": {**_COMMON_OPTIONS,
                    "renderDistance": "4",
                    "maxFps": "260",
                    "particles": "2",
                    "mipmapLevels": "0",
                    "ao": "0"},
        "angelica": {
            "quality": {"biome_blend_radius": 1, "biome_blend_mode": "FAST",
                        "texture_filter_mode": "NONE",
                        "mipmap_generation": "VANILLA"},
            "advanced": {"multi_draw_mode": "DIRECT",
                         "streaming_upload_strategy": "BUFFER_SUB_DATA"},
            "performance": {"chunk_builder_threads": 4,
                            "section_gated_tesr_culling": True},
            "reducer": {"unfocused_volume": 0, "minimized_volume": 0}},
        "resolution": "40-50%",
    },
    # lowend: слабые телефоны (3-4 ГБ RAM, бюджетные Adreno/Mali):
    # дальность 4, без мипмапов и AO, тени сущностей off, потоки чанков = 2
    # (на 4-ядерном CPU лишние потоки только дерутся за ресурсы и память).
    "lowend": {
        "options": {**_COMMON_OPTIONS,
                    "renderDistance": "4",
                    "maxFps": "260",
                    "particles": "2",
                    "mipmapLevels": "0",
                    "ao": "0",
                    "entityShadows": "false"},
        "angelica": {
            "quality": {"biome_blend_radius": 1, "biome_blend_mode": "FAST",
                        "texture_filter_mode": "NONE",
                        "mipmap_generation": "VANILLA"},
            "advanced": {"multi_draw_mode": "DIRECT",
                         "streaming_upload_strategy": "BUFFER_SUB_DATA"},
            "performance": {"chunk_builder_threads": 2,
                            "section_gated_tesr_culling": True},
            "reducer": {"unfocused_volume": 0, "minimized_volume": 0}},
        "resolution": "40%",
    },
}
# Совместимость со старым именем (snapshot phone-options.txt и тесты импортируют PHONE_OPTIONS)
PHONE_OPTIONS = PROFILES["balanced"]["options"]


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
def patch_options(src_path, options=None):
    options = options or PHONE_OPTIONS
    lines = open(src_path, encoding="utf-8", errors="ignore").read().splitlines()
    out, seen = [], set()
    for ln in lines:
        if ":" in ln and not ln.lstrip().startswith("#"):
            k = ln.split(":", 1)[0].strip()
            if k in options:
                out.append(f"{k}:{options[k]}"); seen.add(k); continue
        out.append(ln)
    for k, v in options.items():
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


# --- LowEnd hotfix zip -------------------------------------------------------
# Отдельный маленький архив с уже пропатченными конфигами для слабых телефонов
# (3-4 ГБ RAM): накладывается поверх обычной установки заменой файлов в папке
# версии, откатывается возвратом бэкапа конфигов. Моды (jar) НЕ трогаем —
# отключение jar'ов сервер не простит (несовпадение списка модов).
LOWEND_OPTIONS = PROFILES["lowend"]["options"]
LOWEND_ANGELICA = PROFILES["lowend"]["angelica"]
LOWEND_README = """NTNH LOWEND FIX — оптимизация для слабых телефонов (3-4 ГБ RAM)

ЧТО ЭТО
Набор конфигов поверх обычной телефонной сборки: графика выкручена в минимум
(дальность 4, без мипмапов/AO/теней сущностей, эффекты DynamicSurroundings и
звуковые фильтры выключены, Angelica в самом лёгком пресете). Моды НЕ трогаются.

КАК ВКЛЮЧИТЬ
1. Сделай бэкап: в папке версии (FCL/.minecraft/versions/NTNH Phone/)
   переименуй папку config -> config-backup, а файл options.txt -> options.txt.bak
2. Распакуй этот zip ВНУТРЬ папки версии с заменой файлов.
3. В настройках версии FCL проверь три вещи:
   - Рендерер: на телефонах с Adreno сравни MobileGlues и Zink в настройках
     рендерера версии — оставь тот, что даст больше FPS в мире;
     на Mali оставляй MobileGlues.
   - Разрешение рендера: 40-50%.
   - Память игре: 1536-1792 МБ (на 3-4 ГБ телефонах больше выделять нельзя —
     Android начнёт убивать процесс).
   - JVM-аргумент -Dceleritas.lwjglService=... не трогать!
4. Запусти игру. Первый заход в мир прогружается дольше обычного — подожди.

КАК ОТКАТИТЬ
Удали папку config и options.txt из папки версии, верни config-backup -> config
и options.txt.bak -> options.txt. Всё как было.

ЧЕСТНО ПРО ОЖИДАНИЯ
Ванильный Minecraft 60 FPS и NTNH (170+ модов, Angelica с OpenGL 3.3) —
несравнимые нагрузки: 60 FPS от ваниллы здесь не будет. Этот набор убирает
лишнюю работу с процессора и памяти; сколько даст конкретно на твоём
телефоне — зависит от рендерера (пункт 3 выше важнее всего остального).
"""


def make_lowend_zip(out_path):
    """Собирает NTNH-LowEnd-Fix.zip: только изменённые конфиги + options.txt
    + README-LOWEND.txt (инструкция по включению/откату на самом устройстве).
    Источник — репозиторные config/ (пристиновые), патчи = профиль lowend
    (дублируют пары замен из основного прохода сборки — держать синхронно)."""
    files = [
        "config/angelica.cfg",
        "config/angelica-options.json",
        "config/angelica-modules.cfg",
        "config/Betterloadingscreen/betterloadingscreen.cfg",
        "config/dsurround/dsurround.cfg",
        "config/soundfilters.cfg",
        "config/blur.cfg",
        "config/EntityRenderDistanceExtender.cfg",
    ]
    stage = tempfile.mkdtemp(prefix="ntnh-lowend-")
    try:
        for rel in files:
            dst = os.path.join(stage, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(ROOT, rel), dst)
        cfg = lambda rel: os.path.join(stage, rel)  # noqa: E731
        patch_text_file(cfg("config/angelica.cfg"),
                        [("I:fontAAMode=2", "I:fontAAMode=0")])
        ao_path = cfg("config/angelica-options.json")
        ao = json.load(open(ao_path, encoding="utf-8"))
        for section, kv in LOWEND_ANGELICA.items():
            ao.setdefault(section, {}).update(kv)
        with open(ao_path, "w", encoding="utf-8") as fh:
            json.dump(ao, fh, indent=2)
        patch_text_file(cfg("config/angelica-modules.cfg"),
                        [("S:gpuCullingMode=COMPUTE", "S:gpuCullingMode=CPU_ONLY"),
                         ("B:enableFontRenderer=true", "B:enableFontRenderer=false"),
                         ("B:enablePanoramaBlurShader=true", "B:enablePanoramaBlurShader=false"),
                         ("I:shadowTileEntityMaxDistance=32", "I:shadowTileEntityMaxDistance=8")])
        patch_text_file(cfg("config/Betterloadingscreen/betterloadingscreen.cfg"),
                        [("B:threadedRendering=true", "B:threadedRendering=false")])
        patch_text_file(cfg("config/dsurround/dsurround.cfg"),
                        [("I:\"Particle Count Base\"=100", "I:\"Particle Count Base\"=30"),
                         ("I:\"Special Effect Range\"=16", "I:\"Special Effect Range\"=10"),
                         ("I:\"Number Normal Channels\"=28", "I:\"Number Normal Channels\"=16"),
                         ('B:"Enable Biome Sounds"=true', 'B:"Enable Biome Sounds"=false'),
                         ("B:Enabled=true", "B:Enabled=false"),
                         ('B:"Elevation Haze"=true', 'B:"Elevation Haze"=false'),
                         ("B:Footsteps=true", "B:Footsteps=false"),
                         ('B:"Disable Weather Effects"=false', 'B:"Disable Weather Effects"=true')])
        patch_text_file(cfg("config/soundfilters.cfg"),
                        [('B:"Use Occluded Sounds (muting sounds behind solid walls)?"=true',
                          'B:"Use Occluded Sounds (muting sounds behind solid walls)?"=false'),
                         ('B:"Use Low Pass?"=true', 'B:"Use Low Pass?"=false'),
                         ('B:"Use Reverb?"=true', 'B:"Use Reverb?"=false')])
        patch_text_file(cfg("config/blur.cfg"),
                        [("I:radius=6", "I:radius=1"), ("I:fadeTime=200", "I:fadeTime=0")])
        patch_text_file(cfg("config/EntityRenderDistanceExtender.cfg"),
                        [('S:"Extended Render Distance Multiplier"=1.5',
                          'S:"Extended Render Distance Multiplier"=0.75')])
        with open(os.path.join(stage, "options.txt"), "w", encoding="utf-8") as f:
            f.write(patch_options(os.path.join(ROOT, "options.txt"), LOWEND_OPTIONS))
        with open(os.path.join(stage, "README-LOWEND.txt"), "w", encoding="utf-8") as f:
            f.write(LOWEND_README)
        parent = os.path.dirname(os.path.abspath(out_path))
        os.makedirs(parent, exist_ok=True)
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
            for base, _dirs, names in os.walk(stage):
                for fn in names:
                    full = os.path.join(base, fn)
                    z.write(full, os.path.relpath(full, stage))
        return os.path.getsize(out_path)
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _sys_is64bit_refs(data):
    """Индексы Methodref на org/lwjgl/Sys.is64Bit()Z в constant pool .class файла."""
    if len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
        return []
    o = 8
    cnt = struct.unpack(">H", data[o:o + 2])[0]
    o += 2
    cp = [None] * cnt
    i = 1
    while i < cnt:
        tag = data[o]
        o += 1
        if tag == 1:
            ln = struct.unpack(">H", data[o:o + 2])[0]
            o += 2
            cp[i] = ("U", data[o:o + ln].decode("utf-8", "replace"))
            o += ln
        elif tag in (7, 8, 16, 19, 20):
            cp[i] = ("R", tag, struct.unpack(">H", data[o:o + 2])[0])
            o += 2
        elif tag in (9, 10, 11, 12, 17, 18):
            a, b = struct.unpack(">HH", data[o:o + 4])
            o += 4
            cp[i] = ("R2", tag, a, b)
        elif tag == 15:
            cp[i] = ("MH", data[o], struct.unpack(">H", data[o + 1:o + 3])[0])
            o += 3
        elif tag in (3, 4):
            cp[i] = ("N", tag)
            o += 4
        elif tag in (5, 6):
            cp[i] = ("L", tag)
            o += 8
            i += 1
        else:
            break
        i += 1

    def _u(x):
        e = cp[x] if 0 <= x < len(cp) else None
        return e[1] if e and e[0] == "U" else None

    refs = []
    for idx, e in enumerate(cp):
        if e and e[0] == "R2" and e[1] == 10:
            owner = _u(cp[e[2]][2]) if cp[e[2]] and cp[e[2]][0] == "R" else None
            nat = cp[e[3]] if cp[e[3]] and cp[e[3]][0] == "R2" else None
            if owner == "org/lwjgl/Sys" and nat and _u(nat[2]) == "is64Bit" and _u(nat[3]) == "()Z":
                refs.append(idx)
    return refs


def patch_angelica_sys_stub(jar_path):
    """Заменяет вызовы org.lwjgl.Sys.is64Bit() в Celeritas Pointer на iconst_1.

    В FCL рантайме LWJGL2 подменён на lwjglx (lwjgl3ify): там org.lwjgl.Sys —
    сгенерированная заглушка, is64Bit() бросает UnsupportedOperationException.
    Pointer.<clinit> (POINTER_SIZE) вызывается при инициализации LWJGL2Service,
    поэтому первый же доступ к LWJGLServiceProvider умирает с
    NoClassDefFoundError: Could not initialize class ...LWJGLServiceProvider
    (лог Tecno/Mali-G57 22:09 и 22:15, ShaderLoader.useLegacyGlsl:41).
    На телефоне всегда 64 бита (arm64) -> iconst_1 + nop + nop, длина кода та же.
    Возвращает число заменённых вызовов.
    """
    patched = 0
    with zipfile.ZipFile(jar_path) as zin:
        infos = zin.infolist()
        changed = {}
        for info in infos:
            if not info.filename.endswith("celeritas/lwjgl/lwjgl2/memory/Pointer.class"):
                continue
            data = zin.read(info.filename)
            refs = _sys_is64bit_refs(data)
            if not refs:
                continue
            buf = bytearray(data)
            for ref in refs:
                pat = bytes([0xB8]) + struct.pack(">H", ref)  # invokestatic #ref
                start = 0
                while True:
                    j = bytes(buf).find(pat, start)
                    if j < 0:
                        break
                    buf[j:j + 3] = bytes([0x04, 0x00, 0x00])  # iconst_1; nop; nop
                    patched += 1
                    start = j + 3
            changed[info.filename] = bytes(buf)
        if not changed or patched == 0:
            return 0
        tmp_path = jar_path + ".tmp-patched"
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in infos:
                zout.writestr(info, changed.get(info.filename, zin.read(info.filename)))
    os.replace(tmp_path, jar_path)
    return patched


def patch_lwjgl2_debugsupport_neutralize(jar_path):
    """Отключает LWJGL2DebugSupport в LWJGL2Service (base + versions/17).

    NTNH-DIAG (лог p2cyv6m): LWJGL2Service.<clinit> делает
    `new LWJGL2DebugSupport()`, а верификация этого класса тянет
    KHRDebugCallback$Handler (и семейство ARB/AMD), которого нет в рантайме
    FCL ни под именем org.lwjgl.*, ни под org.lwjglx.*:
    в lwjgl3ify-совместимости KHRDebugCallback — сам интерфейс LWJGL3, без
    вложенного $Handler, а `new` по интерфейсу верификатор не пропустит.
    DebugSupport нужен только для GL-debug-колбэков (setupDebugCallback у
    GLDebug); на телефоне они не работают в принципе. Поэтому:
    1) в <clinit> `new LWJGL2DebugSupport; dup; invokespecial <init>` (7 байт)
       заменяется на `aconst_null` + 6×nop — поле debugSupport = null, класс
       DebugSupport никогда не загружается;
    2) тела setupDebugCallback/disableDebugCallback заменяются на заглушки
       (return 0 / return) — без ветвлений, StackMapTable не нужен, чтобы
       null-поле никогда не вызывало NPE у вызывающих (GLDebug).
    Возвращает число изменённых классов.
    """
    STUB_SETUP = b"\x03\xac"   # iconst_0; ireturn
    STUB_DISABLE = b"\xb1"     # return
    patched_classes = 0
    with zipfile.ZipFile(jar_path) as zin:
        infos = zin.infolist()
        changed = {}
        for info in infos:
            if not info.filename.endswith("celeritas/lwjgl/lwjgl2/LWJGL2Service.class"):
                continue
            data = zin.read(info.filename)
            if len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
                continue
            cnt, cp, cp_end = _cp_parse(data)

            def utf8_of(idx):
                e = cp.get(idx)
                return e[3].decode("utf-8", "replace") if e and e[0] == 1 else None

            def class_of(idx):
                e = cp.get(idx)
                if e and e[0] == 7:
                    return utf8_of(e[3])
                return None

            def ref_of(idx):
                e = cp.get(idx)
                if e and e[0] in (9, 10, 11):
                    clang = class_of(e[3][0])
                    nat = cp.get(e[3][1])
                    if nat and nat[0] == 12:
                        return clang, utf8_of(nat[3][0]), utf8_of(nat[3][1])
                return None

            # ---- собрать все методы: (name, code_attr_len_off, code_body_off, code_off, code_len, max_locals)
            o = cp_end + 6
            ni = struct.unpack(">H", data[o:o + 2])[0]
            o += 2 + 2 * ni

            def skip_methods(o, collect=False):
                n = struct.unpack(">H", data[o:o + 2])[0]
                o += 2
                found = []
                for _ in range(n):
                    acc, nidx, didx, acnt = struct.unpack(">HHHH", data[o:o + 8])
                    o += 8
                    for _ in range(acnt):
                        an, al = struct.unpack(">HI", data[o:o + 6])
                        if collect and utf8_of(an) == "Code":
                            ms, ml, clen = struct.unpack(">HHI", data[o + 6:o + 14])
                            found.append((utf8_of(nidx), o + 2, o + 6, o + 14, clen, ml))
                        o += 6 + al
                return o, found

            o, _ = skip_methods(o)
            o, methods = skip_methods(o, collect=True)
            edits = []  # (start, end, replacement_bytes)
            for mname, len_off, body_off, code_off, clen, ml in methods:
                code = data[code_off:code_off + clen]
                if mname == "<clinit>":
                    # ищем `new LWJGL2DebugSupport; dup; invokespecial <init>` ровно 7 байт
                    for k in range(0, len(code) - 6):
                        if code[k] == 0xBB and code[k + 3] == 0x59 and code[k + 4] == 0xB7:
                            ci = struct.unpack(">H", code[k + 1:k + 3])[0]
                            mi = struct.unpack(">H", code[k + 5:k + 7])[0]
                            if class_of(ci) == "org/taumc/celeritas/lwjgl/lwjgl2/LWJGL2DebugSupport":
                                r = ref_of(mi)
                                if r and r[0] == "org/taumc/celeritas/lwjgl/lwjgl2/LWJGL2DebugSupport" and r[1] == "<init>":
                                    edits.append((code_off + k, code_off + k + 7, b"\x01" + b"\x00" * 6))
                                    break
                elif mname in ("setupDebugCallback", "disableDebugCallback"):
                    stub = STUB_SETUP if mname == "setupDebugCallback" else STUB_DISABLE
                    if code != stub:
                        body = struct.pack(">HHI", 1, ml, len(stub)) + stub + struct.pack(">HH", 0, 0)
                        orig_len = struct.unpack(">I", data[len_off:len_off + 4])[0]
                        edits.append((len_off, body_off + orig_len,
                                      struct.pack(">I", len(body)) + body))
            if not edits:
                continue
            buf = bytearray(data)
            for s, e, repl in sorted(edits, key=lambda x: x[0], reverse=True):
                buf[s:e] = repl
            changed[info.filename] = bytes(buf)
            patched_classes += 1
        if not changed:
            return 0
        tmp_path = jar_path + ".tmp-nosupport"
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in infos:
                zout.writestr(info, changed.get(info.filename, zin.read(info.filename)))
    os.replace(tmp_path, jar_path)
    return patched_classes


def _stub_class_bytes(internal_name, static_methods):
    """Минимальный класс (major 52): публичный, конструктор по умолчанию,
    заданные статические методы-заглушки (возвращают 0/null/ничего)."""
    cp = []
    index = {}

    def add(raw):
        if raw in index:
            return index[raw]
        cp.append(raw)
        idx = len(cp)
        index[raw] = idx
        return idx

    def utf8(s):
        b = s.encode("utf-8")
        return add(b"\x01" + struct.pack(">H", len(b)) + b)

    def cls(name):
        return add(b"\x07" + struct.pack(">H", utf8(name)))

    def nat(n, d):
        return add(b"\x0c" + struct.pack(">HH", utf8(n), utf8(d)))

    def mref(cn, n, d):
        return add(b"\x0a" + struct.pack(">HH", cls(cn), nat(n, d)))

    def arg_locals(desc):
        slots = 0
        i = desc.index("(") + 1
        while desc[i] != ")":
            c = desc[i]
            if c == "[":
                while desc[i] == "[":
                    i += 1
                if desc[i] == "L":
                    i = desc.index(";", i)
                i += 1
                slots += 1
            elif c == "L":
                i = desc.index(";", i) + 1
                slots += 1
            elif c in "JD":
                i += 1
                slots += 2
            else:
                i += 1
                slots += 1
        return slots

    def default_body(desc):
        ret = desc.rsplit(")", 1)[1]
        if ret == "V":
            return b"\xb1", 0
        if ret in ("Z", "B", "C", "S", "I"):
            return b"\x03\xac", 1
        if ret == "J":
            return b"\x09\xad", 2
        if ret == "F":
            return b"\x0b\xae", 1
        if ret == "D":
            return b"\x0e\xaf", 2
        return b"\x01\xb0", 1

    this_c = cls(internal_name)
    super_c = cls("java/lang/Object")
    code_i = utf8("Code")
    obj_init = mref("java/lang/Object", "<init>", "()V")
    meths = []
    meths.append((0x0001, utf8("<init>"), utf8("()V"),
                  b"\x2a\xb7" + struct.pack(">H", obj_init) + b"\xb1", 2, 1))
    for n, d in static_methods:
        body, ms = default_body(d)
        meths.append((0x0009, utf8(n), utf8(d), body, ms, arg_locals(d)))
    out = bytearray()
    out += b"\xca\xfe\xba\xbe" + struct.pack(">HH", 0, 52)
    out += struct.pack(">H", len(cp) + 1)
    for e in cp:
        out += e
    out += struct.pack(">HHH", 0x0021, this_c, super_c)
    out += struct.pack(">H", 0)  # interfaces
    out += struct.pack(">H", 0)  # fields
    out += struct.pack(">H", len(meths))
    for acc, ni, di, body, ms, ml in meths:
        code_attr = struct.pack(">HHI", ms, ml, len(body)) + body + struct.pack(">HH", 0, 0)
        out += struct.pack(">HHHH", acc, ni, di, 1)
        out += struct.pack(">HI", code_i, len(code_attr)) + code_attr
    out += struct.pack(">H", 0)  # class attributes
    return bytes(out)


# Отсутствуют в рантайме FCL под именами org.lwjgl.* (проверено по составу
# app_runtime/lwjgl/3.3.3 из репозитория FoldCraftLauncher; org.lwjglx.* в
# рантайме вообще не существует — рабочие классы живут под org.lwjgl.*):
# на них ссылаются только enum-пробы режимов LWJGL2Service$VAOMode$3 /
# $VertexAttribIMode$2, загружаемые при инициализации enum в create().
# Заглушки с точными дескрипторами нужны лишь чтобы верификация этих классов
# прошла; вызываться на Mali (CORE-режимы) не должны.
LWJGL_MISSING_STUBS = {
    "org/lwjgl/opengl/APPLEVertexArrayObject.class": (
        "org/lwjgl/opengl/APPLEVertexArrayObject",
        [("glGenVertexArraysAPPLE", "()I"),
         ("glDeleteVertexArraysAPPLE", "(I)V"),
         ("glBindVertexArrayAPPLE", "(I)V")],
    ),
    "org/lwjgl/opengl/EXTGpuShader4.class": (
        "org/lwjgl/opengl/EXTGpuShader4",
        [("glVertexAttribIPointerEXT", "(IIIIJ)V")],
    ),
}


def patch_lwjgl_missing_stubs(jar_path):
    """Добавляет в Angelica jar заглушки org.lwjgl-классов, отсутствующих в FCL."""
    with zipfile.ZipFile(jar_path) as zin:
        existing = set(zin.namelist())
        add = {name: _stub_class_bytes(internal, methods)
               for name, (internal, methods) in LWJGL_MISSING_STUBS.items()
               if name not in existing}
        if not add:
            return 0
        tmp_path = jar_path + ".tmp-stubs"
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                zout.writestr(info, zin.read(info.filename))
            for name, data in add.items():
                zi = zipfile.ZipInfo(name)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(zi, data)
    os.replace(tmp_path, jar_path)
    return len(add)


_OPCODE_OPERAND_LEN = {
    0x10: 1, 0x11: 2, 0x12: 1, 0x13: 2, 0x14: 2,
    0x15: 1, 0x16: 1, 0x17: 1, 0x18: 1, 0x19: 1,
    0x36: 1, 0x37: 1, 0x38: 1, 0x39: 1, 0x3A: 1,
    0x84: 2, 0x99: 2, 0x9A: 2, 0x9B: 2, 0x9C: 2, 0x9D: 2, 0x9E: 2, 0x9F: 2,
    0xA0: 2, 0xA1: 2, 0xA2: 2, 0xA3: 2, 0xA4: 2, 0xA5: 2, 0xA6: 2, 0xA7: 2,
    0xA8: 2, 0xA9: 1, 0xB2: 2, 0xB3: 2, 0xB4: 2, 0xB5: 2, 0xB6: 2, 0xB7: 2,
    0xB8: 2, 0xB9: 4, 0xBA: 4, 0xBB: 2, 0xBC: 1, 0xBD: 2, 0xC0: 2, 0xC1: 2,
    0xC5: 3, 0xC6: 2, 0xC7: 2, 0xC8: 4, 0xC9: 4,
}


def _code_instructions(code):
    """Список (offset, opcode) для кода метода (tableswitch/lookupswitch/wide учитываются)."""
    out = []
    i, n = 0, len(code)
    while 0 <= i < n:
        op = code[i]
        out.append((i, op))
        if op == 0xAA:  # tableswitch: default, low, high, (high-low+1) сдвигов по 4 байта
            pad = (4 - ((i + 1) & 3)) & 3
            j = i + 1 + pad
            if j + 12 > n:
                break
            lo, hi = struct.unpack(">ii", code[j + 4:j + 12])
            if hi < lo:
                break
            i = j + 12 + 4 * (hi - lo + 1)
        elif op == 0xAB:  # lookupswitch: default, npairs, npairs пар по 8 байт
            pad = (4 - ((i + 1) & 3)) & 3
            j = i + 1 + pad
            if j + 8 > n:
                break
            npairs = struct.unpack(">i", code[j + 4:j + 8])[0]
            if npairs < 0:
                break
            i = j + 8 + 8 * npairs
        elif op == 0xC4:  # wide: subop + u2 index (+ u2 const для iinc)
            if i + 1 >= n:
                break
            i += 6 if code[i + 1] == 0x84 else 4
        else:
            i += 1 + _OPCODE_OPERAND_LEN.get(op, 0)
    return out


def _cp_ensure_methodrefs(data, specs, tag=10):
    """Гарантирует наличие Methodref'ов specs [(owner,name,desc)] в CP класса,
    дописывая недостающие записи в конец CP (индексы старых не меняются).
    Возвращает (data, {spec: index}). Идемпотентно.
    tag=10 — обычный Methodref (invokevirtual/invokestatic/special),
    tag=11 — InterfaceMethodref (только для invokeinterface: верификатор
    отклоняет invokeinterface с обычным Methodref — VerifyError
    'Illegal type at constant pool entry', лог S4odjk2)."""
    cnt, entries, cp_end = _cp_parse(data)

    def u8(i):
        e = entries.get(i)
        return e[3] if e and e[0] == 1 else None

    def cname(i):
        e = entries.get(i)
        return u8(e[3]) if e and e[0] == 7 else None

    utf8_map, class_map, nt_map, mr_map = {}, {}, {}, {}
    for idx, (etag, s, e, p) in entries.items():
        if etag == 1:
            utf8_map.setdefault(p, idx)
        elif etag == 7:
            class_map.setdefault(u8(p), idx)
        elif etag == 12:
            nt_map.setdefault((u8(p[0]), u8(p[1])), idx)
        elif etag == 10 or etag == 11:
            nt = entries.get(p[1])
            if nt and nt[0] == 12:
                mr_map.setdefault((etag, cname(p[0]), u8(nt[3][0]), u8(nt[3][1])), idx)
    raw = []
    next_idx = cnt

    def add(entry):
        nonlocal next_idx
        raw.append(entry)
        i = next_idx
        next_idx += 1
        return i

    def ensure_utf8(s):
        b = s.encode("utf-8")
        if b in utf8_map:
            return utf8_map[b]
        i = add(b"\x01" + struct.pack(">H", len(b)) + b)
        utf8_map[b] = i
        return i

    def ensure_class(name):
        key = name.encode("utf-8")
        if key in class_map:
            return class_map[key]
        i = add(b"\x07" + struct.pack(">H", ensure_utf8(name)))
        class_map[key] = i
        return i

    def ensure_nt(n, d):
        key = (n.encode("utf-8"), d.encode("utf-8"))
        if key in nt_map:
            return nt_map[key]
        i = add(b"\x0c" + struct.pack(">HH", ensure_utf8(n), ensure_utf8(d)))
        nt_map[key] = i
        return i

    result = {}
    for owner, name, desc in specs:
        key = (tag, owner.encode("utf-8"), name.encode("utf-8"), desc.encode("utf-8"))
        if key in mr_map:
            result[(owner, name, desc)] = mr_map[key]
            continue
        ci = ensure_class(owner)
        ni = ensure_nt(name, desc)
        i = add(bytes([tag]) + struct.pack(">HH", ci, ni))
        mr_map[key] = i
        result[(owner, name, desc)] = i
    if not raw:
        return data, result
    out = bytearray(data)
    out[cp_end:cp_end] = b"".join(raw)
    out[8:10] = struct.pack(">H", next_idx)
    return bytes(out), result


def _class_code_attrs(data):
    """[(name, desc, len_off, maxs_off, max_locals, code_off, code_len, attr_end)]
    для всех методов класса с Code-атрибутом."""
    cnt, entries, cp_end = _cp_parse(data)

    def u8(i):
        e = entries.get(i)
        return e[3].decode("utf-8", "replace") if e and e[0] == 1 else None

    o = cp_end + 6
    ni = struct.unpack(">H", data[o:o + 2])[0]
    o += 2 + 2 * ni

    def skip(o, collect):
        n = struct.unpack(">H", data[o:o + 2])[0]
        o += 2
        found = []
        for _ in range(n):
            acc, nidx, didx, acnt = struct.unpack(">HHHH", data[o:o + 8])
            o += 8
            for _ in range(acnt):
                an, al = struct.unpack(">HI", data[o:o + 6])
                if collect and u8(an) == "Code":
                    ms, ml, clen = struct.unpack(">HHI", data[o + 6:o + 14])
                    found.append((u8(nidx), u8(didx), o + 2, o + 6, ml, o + 14, clen, o + 6 + al))
                o += 6 + al
        return o, found

    o, _ = skip(o, False)
    o, found = skip(o, True)
    return entries, found


def _code_attr_edit(attr, new_code, max_stack):
    """Правка (start, end, replacement) полной замены Code-атрибута метода:
    новый код без exception-таблицы и без StackMapTable (только для
    прямолинейных тел без ветвлений — такой паттерн уже используется в
    patch_lwjgl2_debugsupport_neutralize)."""
    _n, _d, len_off, _ms, ml, _code_off, _clen, attr_end = attr
    body = struct.pack(">HHI", max_stack, ml, len(new_code)) + new_code + struct.pack(">HH", 0, 0)
    return (len_off, attr_end, struct.pack(">I", len(body)) + body)


# Поля ContextCapabilities, которых нет у LWJGL3 в FCL (OpenGL45 и
# GL_ARB_direct_state_access отсутствуют; есть только до OpenGL44).
# Чтения подменяются на false: isOpenGLVersionSupported(4,5)=false и
# GL_ARB_direct_state_access=false (DSA-пути Angelica не включатся и
# не полезут в отсутствующие DSA-методы).
_CAPS_FALSE_FIELDS = {("GL_ARB_direct_state_access", "Z"), ("OpenGL45", "Z")}


def _cp_ensure_strings(data, values):
    """Гарантирует String-константы values в CP класса; возвращает (data, {value: index})."""
    cnt, entries, cp_end = _cp_parse(data)

    def u8(i):
        e = entries.get(i)
        return e[3] if e and e[0] == 1 else None

    utf8_map, str_map = {}, {}
    for idx, (tag, s, e, p) in entries.items():
        if tag == 1:
            utf8_map.setdefault(p, idx)
        elif tag == 8:
            str_map.setdefault(u8(p), idx)
    raw = []
    next_idx = cnt

    def add(entry):
        nonlocal next_idx
        raw.append(entry)
        i = next_idx
        next_idx += 1
        return i

    def ensure_utf8(s):
        b = s.encode("utf-8")
        if b in utf8_map:
            return utf8_map[b]
        i = add(b"\x01" + struct.pack(">H", len(b)) + b)
        utf8_map[b] = i
        return i

    result = {}
    for v in values:
        b = v.encode("utf-8")
        if b in str_map:
            result[v] = str_map[b]
            continue
        i = add(b"\x08" + struct.pack(">H", ensure_utf8(v)))
        str_map[b] = i
        result[v] = i
    if not raw:
        return data, result
    out = bytearray(data)
    out[cp_end:cp_end] = b"".join(raw)
    out[8:10] = struct.pack(">H", next_idx)
    return bytes(out), result


def patch_configchecker_dialogs(jar_path):
    """Config Checker Mod (concheckrmd) на телефоне: в Main.preInit при
    нехватке JVM-памяти относительно порогов из конфига (2048/3072 MB —
    на телефоне FCL выделяет меньше) мод показывает МОДАЛЬНЫЙ Swing-диалог
    JOptionPane.showMessageDialog и блокирует Client thread до нажатия OK
    (при <2048 MB после OK ещё и exitJava). На Android Swing-окна нет —
    диалог не виден и нажать нечего: игра висит на ~18% загрузки навсегда
    (лог fml-client-latest, обрыв на 'Sending FMLPreInitializationEvent to
    mod concheckrmd'). На десктопе пользователь жмёт OK и не замечает.

    Глушим тела meetsrequiredram/meetsrecommendedram (диалоги RAM) +
    displaycustommessage/launchwebpage (кастомный попап и браузер —
    Desktop.browse на Android бросил бы RuntimeException вне catch).
    Тела — чистый return, прямолинейно, StackMap не нужен.
    Возвращает число изменённых методов. Идемпотентна.
    """
    TARGET = "com/matt_r__/ConfigChecker/Main.class"
    METHODS = {"meetsrequiredram", "meetsrecommendedram",
               "displaycustommessage", "launchwebpage"}
    with zipfile.ZipFile(jar_path) as zin:
        if TARGET not in zin.namelist():
            return 0
        data = zin.read(TARGET)
        if len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
            return 0
        _entries, attrs = _class_code_attrs(data)
        edits = []
        for a in attrs:
            if a[0] in METHODS:
                edit = _code_attr_edit(a, b"\xb1", 1)   # return
                if data[edit[0]:edit[1]] != edit[2]:
                    edits.append(edit)
        if not edits:
            return 0
        buf = bytearray(data)
        for s, e, repl in sorted(edits, key=lambda x: x[0], reverse=True):
            buf[s:e] = repl
        data = bytes(buf)
        infos = zin.infolist()
        tmp_path = jar_path + ".tmp-concheck"
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in infos:
                zout.writestr(info, data if info.filename == TARGET else zin.read(info.filename))
    os.replace(tmp_path, jar_path)
    return len(edits)


def patch_curvypipes_native_loader(jar_path):
    """Curvy Pipes на телефоне: собственный NativeLoader извлекает
    NativeLoader-aarch64.so в ./natives (каталог версии на внешней памяти)
    и грузит его через System.load. Android-линкер запрещает dlopen из
    /storage/emulated/0 для неймспейса приложения (permitted_paths не
    включает внешнее хранилище) -> UnsatisfiedLinkError -> FML fatal на
    переходе CONSTRUCTING->PREINITIALIZATION (лог KuWGBSK).

    Переписываем <clinit> cyb0124/NativeLoader: статик-поля те же
    (ARCH="aarch64", IS_WINDOWS=false — их читает Mod.class), ресурс тот же,
    но извлечение — в java.io.tmpdir (приватный кэш FCL под /data/data/...,
    линкеру разрешён), и System.load уже оттуда. Тело прямолинейное.

    Плюс: сам NativeLoader-aarch64.so в jar — glibc-сборка (DT_NEEDED
    libc.so.6): Bionic её не загрузит никогда (лог 7fbsQAY: dlopen из
    tmpdir прошёл, но 'library "libc.so.6" not found'). Подменяем запись
    jar на android/native/NativeLoader-aarch64.so (пересобранный шим с
    той же семантикой, DT_NEEDED libc.so; исходник — android/native/shim.c).
    Признак glibc-записи — строка "libc.so.6" в её байтах.
    Возвращает 1, если что-то изменено. Идемпотентна.
    """
    TARGET = "cyb0124/NativeLoader.class"
    NL = "cyb0124/NativeLoader"
    with zipfile.ZipFile(jar_path) as zin:
        if TARGET not in zin.namelist():
            return 0
        data = zin.read(TARGET)
        if len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
            return 0
        data, strs = _cp_ensure_strings(data, ["java.io.tmpdir", "NativeLoader-aarch64.so",
                                               "/NativeLoader-aarch64.so", "aarch64"])
        mr_specs = [
            ("java/lang/System", "getProperty", "(Ljava/lang/String;)Ljava/lang/String;"),
            ("java/nio/file/Paths", "get", "(Ljava/lang/String;[Ljava/lang/String;)Ljava/nio/file/Path;"),
            ("java/lang/Class", "getResourceAsStream", "(Ljava/lang/String;)Ljava/io/InputStream;"),
            ("org/apache/commons/io/IOUtils", "toByteArray", "(Ljava/io/InputStream;)[B"),
            ("java/nio/file/Files", "write", "(Ljava/nio/file/Path;[B[Ljava/nio/file/OpenOption;)Ljava/nio/file/Path;"),
            ("java/io/InputStream", "close", "()V"),
            ("java/lang/System", "load", "(Ljava/lang/String;)V"),
        ]
        data, mr = _cp_ensure_methodrefs(data, mr_specs)
        # Path — интерфейс: нужен InterfaceMethodref (tag=11), обычный
        # Methodref верификатор отклоняет (лог S4odjk2, VerifyError).
        path_tostring = ("java/nio/file/Path", "toString", "()Ljava/lang/String;")
        data, imr = _cp_ensure_methodrefs(data, [path_tostring], tag=11)
        entries, attrs = _class_code_attrs(data)

        def u8s(i):
            e = entries.get(i)
            return e[3].decode("utf-8", "replace") if e and e[0] == 1 else None

        def cname(i):
            e = entries.get(i)
            return u8s(e[3]) if e and e[0] == 7 else None

        def find_spec(tag, owner, name, desc):
            for idx, (t, s, e2, p) in entries.items():
                if t != tag:
                    continue
                if tag == 7:
                    if cname(idx) == owner:
                        return idx
                elif tag == 9:
                    nt = entries.get(p[1])
                    if cname(p[0]) == owner and nt and nt[0] == 12 \
                            and u8s(nt[3][0]) == name and u8s(nt[3][1]) == desc:
                        return idx
            return None

        fr_arch = find_spec(9, NL, "ARCH", "Ljava/lang/String;")
        fr_win = find_spec(9, NL, "IS_WINDOWS", "Z")
        fr_create = find_spec(9, "java/nio/file/StandardOpenOption", "CREATE", "Ljava/nio/file/StandardOpenOption;")
        fr_trunc = find_spec(9, "java/nio/file/StandardOpenOption", "TRUNCATE_EXISTING", "Ljava/nio/file/StandardOpenOption;")
        cl_str = find_spec(7, "java/lang/String", None, None)
        cl_opt = find_spec(7, "java/nio/file/OpenOption", None, None)
        cl_nl = find_spec(7, NL, None, None)
        if None in (fr_arch, fr_win, fr_create, fr_trunc, cl_str, cl_opt, cl_nl):
            return 0
        attr = None
        for a in attrs:
            if a[0] == "<clinit>" and a[1] == "()V":
                attr = a
                break
        if attr is None:
            return 0

        def ldcw(idx):
            return b"\x13" + struct.pack(">H", idx)

        def inv(op, spec):
            return bytes([op]) + struct.pack(">H", mr[spec])

        body = b"".join([
            b"\x03",                                            # iconst_0
            b"\xb3" + struct.pack(">H", fr_win),                # putstatic IS_WINDOWS
            ldcw(strs["aarch64"]),
            b"\xb3" + struct.pack(">H", fr_arch),               # putstatic ARCH
            ldcw(strs["java.io.tmpdir"]),
            inv(0xB8, mr_specs[0]),                             # System.getProperty
            b"\x4b",                                            # astore_0 (tmpdir)
            b"\x2a",                                            # aload_0
            b"\x04",                                            # iconst_1
            b"\xbd" + struct.pack(">H", cl_str),                # anewarray String
            b"\x59",                                            # dup
            b"\x03",                                            # iconst_0
            ldcw(strs["NativeLoader-aarch64.so"]),
            b"\x53",                                            # aastore
            inv(0xB8, mr_specs[1]),                             # Paths.get
            b"\x4c",                                            # astore_1 (path)
            ldcw(cl_nl),                                        # NativeLoader.class
            ldcw(strs["/NativeLoader-aarch64.so"]),
            inv(0xB6, mr_specs[2]),                             # getResourceAsStream
            b"\x4d",                                            # astore_2 (stream)
            b"\x2c",                                            # aload_2
            inv(0xB8, mr_specs[3]),                             # IOUtils.toByteArray
            b"\x4e",                                            # astore_3 (bytes)
            b"\x2b",                                            # aload_1
            b"\x2d",                                            # aload_3
            b"\x05",                                            # iconst_2
            b"\xbd" + struct.pack(">H", cl_opt),                # anewarray OpenOption
            b"\x59\x03",                                        # dup; iconst_0
            b"\xb2" + struct.pack(">H", fr_create),             # getstatic CREATE
            b"\x53",                                            # aastore
            b"\x59\x04",                                        # dup; iconst_1
            b"\xb2" + struct.pack(">H", fr_trunc),              # getstatic TRUNCATE_EXISTING
            b"\x53",                                            # aastore
            inv(0xB8, mr_specs[4]),                             # Files.write
            b"\x57",                                            # pop
            b"\x2c",                                            # aload_2
            inv(0xB6, mr_specs[5]),                             # InputStream.close
            b"\x2b",                                            # aload_1
            b"\xb9" + struct.pack(">H", imr[path_tostring]) + b"\x01\x00",  # invokeinterface Path.toString: count=1 (receiver)
            inv(0xB8, mr_specs[6]),                             # System.load
            b"\xb1",                                            # return
        ])
        # glibc-.so внутри jar подменяем на Android-сборку (см. докстринг)
        so_name = "NativeLoader-aarch64.so"
        so_new = None
        if so_name in zin.namelist() and b"libc.so.6" in zin.read(so_name):
            asset = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "native", so_name)
            if os.path.exists(asset):
                with open(asset, "rb") as fh:
                    so_new = fh.read()
        edit = _code_attr_edit(attr, body, 8)
        if data[edit[0]:edit[1]] == edit[2] and so_new is None:
            return 0
        if data[edit[0]:edit[1]] != edit[2]:
            buf = bytearray(data)
            buf[edit[0]:edit[1]] = edit[2]
            data = bytes(buf)
        infos = zin.infolist()
        tmp_path = jar_path + ".tmp-curvy"
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in infos:
                if info.filename == TARGET:
                    payload = data
                elif so_new is not None and info.filename == so_name:
                    payload = so_new
                else:
                    payload = zin.read(info.filename)
                zout.writestr(info, payload)
    os.replace(tmp_path, jar_path)
    return 1


def patch_lwjgl2_lwjgl3_compat(jar_path):
    """Совместимость LWJGL2-пути Angelica (LWJGL2Service + Lwjgl2GLRenderBackend)
    с LWJGL3-классами, которые реально лежат в рантайме FCL (org.lwjgl.*).

    Лог uinUzfu: игра доходит до загрузки ресурсов — но как только
    экран загрузки рисуется через GlStreamingRing, падает
    NoSuchMethodError: GL32.glFenceSync(II)Lorg/lwjgl/opengl/GLSync;.
    В LWJGL3 sync-методы GL32 принимают/возвращают long, а полных
    сверок на уровне членов по всему jar нашлись ещё расхождения,
    которые вылезли бы следующими крашами. Чиним пакетом (base + versions/17):

    1) ContextCapabilities.OpenGL45 / .GL_ARB_direct_state_access: getfield
       на эти поля заменяется на pop;iconst_0;nop (во всех классах).
    2) LWJGL2Service sync-методы (glFenceSync/glClientWaitSync/glWaitSync/
       glDeleteSync/glGetSynci) обращались к LWJGL2-объекту GLSync и к
       отсутствующим сигнатурам GL32. В этом бэкенде sync и так фактически
       «всегда готово» (GlFence.isCompleted смотрит buffer[0]==1, а хвост
       glGetSynci всегда пишет 1), поэтому тела заменяются на безопасные
       заглушки: fence=0, clientWait=GL_ALREADY_SIGNALED (0x911A),
       getSynci=GL_SIGNALED (0x911B, хвост с put(0,1) сохранён как есть).
       Никаких нативных вызовов — нет риска ни зависания в ожидании
       никогда не сигналющегося объекта MobileGlues, ни NULL-параметров.
    3) Lwjgl2GLRenderBackend: переименования методов LWJGL2->LWJGL3
       (glTexParameter->glTexParameterfv/iv, GL30.glGetInteger(II)I->
       glGetIntegeri, GL15.glGetQuery->glGetQueryi,
       glGetQueryObjectu->glGetQueryObjectuiv) переписыванием операндов
       invoke на новые Methodref (дописываются в CP);
       issueDrawElements(mode,count,type,ByteBuffer) переписывается на
       LWJGL3-скалярный glDrawElements(IIIJ) с адресом из
       MemoryUtil.memAddress; setupDebugOutput/disableDebugOutput
       нейтрализуются (return 0) — их вызывающий только GLDebug, а
       KHR/ARB/AMD debug-callback классов в FCL нет.
    4) TimerQuery EXT-режим: EXTTimerQuery.glGetQueryObjectuEXT(II)J ->
       glGetQueryObjectui64EXT(II)J.
    5) MemoryStack.pointers([J) и MemoryUtilities.memRealloc звали
       PointerBuffer.flip()/position(I) с возвратом PointerBuffer; в
       LWJGL3 таких дескрипторов нет (есть CustomBuffer-варианты).
       В обоих местах результат сразу выбрасывается (pop), поэтому
       вызов переписывается на CustomBuffer-версию — стек тот же.

    Возвращает число изменённых классов. Идемпотентна.
    """
    GL11 = "org/lwjgl/opengl/GL11"
    GL15 = "org/lwjgl/opengl/GL15"
    GL30 = "org/lwjgl/opengl/GL30"
    DSA = "org/lwjgl/opengl/ARBDirectStateAccess"
    EXTQ = "org/lwjgl/opengl/EXTTimerQuery"
    MEMUTIL = "org/lwjgl/system/MemoryUtil"
    CBUF = "org/lwjgl/system/CustomBuffer"
    PBUF = "org/lwjgl/PointerBuffer"
    CAPS = "org/lwjgl/opengl/ContextCapabilities"

    fv = (GL11, "glTexParameterfv", "(IILjava/nio/FloatBuffer;)V")
    iv = (GL11, "glTexParameteriv", "(IILjava/nio/IntBuffer;)V")
    gei = (GL30, "glGetIntegeri", "(II)I")
    gqi = (GL15, "glGetQueryi", "(II)I")
    gquv = (GL15, "glGetQueryObjectuiv", "(IILjava/nio/IntBuffer;)V")
    draw_j = (GL11, "glDrawElements", "(IIIJ)V")
    memaddr = (MEMUTIL, "memAddress", "(Ljava/nio/ByteBuffer;)J")
    flip_cb = (CBUF, "flip", "()Lorg/lwjgl/system/CustomBuffer;")
    pos_cb = (CBUF, "position", "(I)Lorg/lwjgl/system/CustomBuffer;")
    tq64 = (EXTQ, "glGetQueryObjectui64EXT", "(II)J")

    changed_classes = 0
    with zipfile.ZipFile(jar_path) as zin:
        infos = zin.infolist()
        changed = {}
        for info in infos:
            fn = info.filename
            if not fn.endswith(".class"):
                continue
            data = zin.read(fn)
            if len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
                continue
            orig = data
            is_service = fn.endswith("celeritas/lwjgl/lwjgl2/LWJGL2Service.class")
            is_backend = fn.endswith("glsm/backend/Lwjgl2GLRenderBackend.class")
            is_timer3 = fn.endswith("LWJGL2Service$TimerQueryMode$3.class")
            is_mstack = fn.endswith("lwjgl2/memory/MemoryStack.class")
            is_mutils = fn.endswith("lwjgl2/memory/MemoryUtilities.class")

            specs = []
            renames = []        # (old_spec, new_spec)
            pop_renames = []    # только если следующая инструкция — pop
            if is_backend:
                tpiv = (DSA, "glTextureParameteriv", "(IILjava/nio/IntBuffer;)V")
                specs = [fv, iv, gei, gqi, gquv, draw_j, memaddr, tpiv]
                renames = [
                    ((GL11, "glTexParameter", "(IILjava/nio/FloatBuffer;)V"), fv),
                    ((GL11, "glTexParameter", "(IILjava/nio/IntBuffer;)V"), iv),
                    ((GL30, "glGetInteger", "(II)I"), gei),
                    ((GL15, "glGetQuery", "(II)I"), gqi),
                    ((GL15, "glGetQueryObjectu", "(IILjava/nio/IntBuffer;)V"), gquv),
                    # DSA-методы backend в норме недостижимы (caps DSA=false ->
                    # DSAARB не создаётся), но переименовываем на всякий случай.
                    ((DSA, "glTextureParameter", "(IILjava/nio/IntBuffer;)V"), tpiv),
                ]
            elif is_timer3:
                specs = [tq64]
                renames = [((EXTQ, "glGetQueryObjectuEXT", "(II)J"), tq64)]
            elif is_mstack:
                specs = [flip_cb]
                pop_renames = [((PBUF, "flip", "()Lorg/lwjgl/PointerBuffer;"), flip_cb)]
            elif is_mutils:
                specs = [pos_cb]
                pop_renames = [((PBUF, "position", "(I)Lorg/lwjgl/PointerBuffer;"), pos_cb)]

            mr = {}
            if specs:
                data, mr = _cp_ensure_methodrefs(data, specs)
            entries, attrs = _class_code_attrs(data)

            def u8s(i):
                e = entries.get(i)
                return e[3].decode("utf-8", "replace") if e and e[0] == 1 else None

            def cname(i):
                e = entries.get(i)
                return u8s(e[3]) if e and e[0] == 7 else None

            def refspec(i):
                e = entries.get(i)
                if e and e[0] in (9, 10, 11):
                    nt = entries.get(e[3][1])
                    if nt and nt[0] == 12:
                        return (cname(e[3][0]), u8s(nt[3][0]), u8s(nt[3][1]))
                return None

            def find_ref(owner, name, desc):
                for idx in entries:
                    if refspec(idx) == (owner, name, desc):
                        return idx
                return None

            def find_attr(mname, mdesc):
                for a in attrs:
                    if a[0] == mname and a[1] == mdesc:
                        return a
                return None

            def invk(spec):
                return b"\xb8" + struct.pack(">H", mr[spec])

            edits = []
            replaced_ranges = []  # (start,end) тел, заменённых целиком

            def add_body_replace(mname, mdesc, new_code, max_stack):
                a = find_attr(mname, mdesc)
                if a is None:
                    return
                edit = _code_attr_edit(a, new_code, max_stack)
                if data[edit[0]:edit[1]] != edit[2]:
                    edits.append(edit)
                    replaced_ranges.append((edit[0], edit[1]))

            def in_replaced(off):
                return any(s <= off < e for s, e in replaced_ranges)

            # ---- тела методов по типам классов ----
            if is_service:
                add_body_replace("glFenceSync", "(II)J", b"\x09\xad", 2)              # lconst_0; lreturn
                add_body_replace("glClientWaitSync", "(JIJ)I", b"\x11\x91\x1a\xac", 1)  # sipush 0x911A; ireturn
                add_body_replace("glWaitSync", "(JIJ)V", b"\xb1", 1)                    # return
                add_body_replace("glDeleteSync", "(J)V", b"\xb1", 1)                    # return
                # glGetSynci: только префикс до istore@15, хвост (put(0,1) + return)
                # и его StackMap-кадры остаются как есть.
                a = find_attr("glGetSynci", "(JILjava/nio/IntBuffer;)I")
                if a is not None:
                    code_off, clen = a[5], a[6]
                    code = data[code_off:code_off + clen]
                    if clen >= 33 and code[15] == 0x36 and code[16] == 0x05 \
                            and not code.startswith(b"\x11\x91\x1b"):
                        prefix = b"\x11\x91\x1b" + b"\x00" * 12  # sipush 0x911B (GL_SIGNALED); nop*12
                        edits.append((code_off, code_off + 15, prefix))
            elif is_backend:
                draw_body = b"\x1b\x1c\x1d\x19\x04" + invk(memaddr) + invk(draw_j) + b"\xb1"
                add_body_replace("issueDrawElements", "(IIILjava/nio/ByteBuffer;)V", draw_body, 5)
                add_body_replace("setupDebugOutput",
                                 "(Lcom/gtnewhorizons/angelica/glsm/backend/DebugMessageHandler;)I",
                                 b"\x03\xac", 1)  # iconst_0; ireturn
                add_body_replace("disableDebugOutput", "()I", b"\x03\xac", 1)

            # ---- переименования вызовов (операнды invoke*) ----
            def apply_renames(pairs, need_pop):
                for old_spec, new_spec in pairs:
                    old_idx = find_ref(*old_spec)
                    new_idx = mr.get(new_spec)
                    if old_idx is None or new_idx is None:
                        continue
                    new_op = struct.pack(">H", new_idx)
                    for a in attrs:
                        code_off, clen = a[5], a[6]
                        if in_replaced(code_off):
                            continue
                        code = data[code_off:code_off + clen]
                        ins = _code_instructions(code)
                        for k, (off, op) in enumerate(ins):
                            if op not in (0xB8, 0xB6, 0xB7, 0xB9) or off + 2 >= len(code):
                                continue
                            if struct.unpack(">H", code[off + 1:off + 3])[0] != old_idx:
                                continue
                            if need_pop and not (k + 1 < len(ins) and code[ins[k + 1][0]] == 0x57):
                                continue
                            edits.append((code_off + off + 1, code_off + off + 3, new_op))

            apply_renames(renames, need_pop=False)
            apply_renames(pop_renames, need_pop=True)

            # ---- чтения отсутствующих полей caps -> false (все классы) ----
            cap_idx = set()
            for idx in entries:
                rs = refspec(idx)
                if rs and rs[0] == CAPS and (rs[1], rs[2]) in _CAPS_FALSE_FIELDS:
                    cap_idx.add(idx)
            if cap_idx:
                for a in attrs:
                    code_off, clen = a[5], a[6]
                    if in_replaced(code_off):
                        continue
                    code = data[code_off:code_off + clen]
                    for off, op in _code_instructions(code):
                        if op not in (0xB4, 0xB2) or off + 2 >= len(code):
                            continue
                        if struct.unpack(">H", code[off + 1:off + 3])[0] in cap_idx:
                            repl = b"\x57\x03\x00" if op == 0xB4 else b"\x03\x00\x00"
                            edits.append((code_off + off, code_off + off + 3, repl))

            if edits:
                buf = bytearray(data)
                for s, e, repl in sorted(edits, key=lambda x: x[0], reverse=True):
                    buf[s:e] = repl
                data = bytes(buf)
            if data != orig:
                changed[fn] = data
                changed_classes += 1
        if changed:
            tmp_path = jar_path + ".tmp-compat"
            with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
                for info in infos:
                    zout.writestr(info, changed.get(info.filename, zin.read(info.filename)))
            os.replace(tmp_path, jar_path)
    return changed_classes


def _cp_parse(data):
    """Парсит constant pool: [(tag, start, end, parsed)] с индексами 1..cnt-1 и смещение конца CP."""
    cnt = struct.unpack(">H", data[8:10])[0]
    o = 10
    entries = {}
    i = 1
    while i < cnt:
        start = o
        tag = data[o]
        o += 1
        if tag == 1:
            ln = struct.unpack(">H", data[o:o + 2])[0]
            o += 2
            entries[i] = (tag, start, o + ln, data[o:o + ln])
            o += ln
        elif tag in (7, 8, 16, 19, 20):
            entries[i] = (tag, start, o + 2, struct.unpack(">H", data[o:o + 2])[0])
            o += 2
        elif tag in (9, 10, 11, 12, 17, 18):
            entries[i] = (tag, start, o + 4, struct.unpack(">HH", data[o:o + 4]))
            o += 4
        elif tag == 15:
            entries[i] = (tag, start, o + 3, (data[o], struct.unpack(">H", data[o + 1:o + 3])[0]))
            o += 3
        elif tag in (3, 4):
            entries[i] = (tag, start, o + 4, data[o:o + 4])
            o += 4
        elif tag in (5, 6):
            entries[i] = (tag, start, o + 8, data[o:o + 8])
            o += 8
            i += 1
        else:
            raise ValueError(f"bad CP tag {tag}")
        i += 1
    return cnt, entries, o


def _find_construct_instance_code(data, cp, cnt, cp_end):
    """Смещения внутри constructInstance: (attr_len_off, code_len_off, code_start, code_len, exc_type_off)."""
    def U(x):
        e = cp[x]
        return e[3].decode("utf-8", "replace") if e and e[0] == 1 else None
    o = cp_end + 6
    ni = struct.unpack(">H", data[o:o + 2])[0]
    o += 2 + 2 * ni

    def skip_member(o, want_name=None):
        acc, nidx, didx, acnt = struct.unpack(">HHHH", data[o:o + 8])
        o += 8
        found = None
        for _ in range(acnt):
            attr_len_off = o + 2
            an, al = struct.unpack(">HI", data[o:o + 6])
            o += 6
            if want_name and U(nidx) == want_name and U(an) == "Code":
                maxs, maxl, clen = struct.unpack(">HHI", data[o:o + 8])
                exc_off = o + 8 + clen + 2
                found = (attr_len_off, o + 4, o + 8, clen, exc_off + 6)
            o += al
        return o, found

    nf = struct.unpack(">H", data[o:o + 2])[0]
    o += 2
    for _ in range(nf):
        o, _ = skip_member(o)
    nm = struct.unpack(">H", data[o:o + 2])[0]
    o += 2
    for _ in range(nm):
        o, found = skip_member(o, "constructInstance")
        if found:
            return found
    return None


def patch_provider_diagnostic(jar_path):
    """Диагностика инициализации LWJGLServiceProvider в Angelica jar.

    constructInstance ловит только ReflectiveOperationException и превращает в
    AssertionError; настоящая причина (ExceptionInInitializerError из Class.forName
    или исключение create()) тонет в debug-логе BackendManager. Патч расширяет
    перехват до Throwable и печатает полный стек в System.err с маркером NTNH-DIAG
    в самом начале обработчика (сразу после astore_1), после чего выполнение
    проваливается в оригинальный код (new AssertionError... athrow) — семантика
    не меняется. Вставка в начале обработчика: handler_pc и фрейм на нём остаются
    валидны, новых целей ветвления нет, пик стека (2) не превышает исходный
    max_stack. Возвращает число пропатченных классов.

    Первая версия патча вставляла печать перед финальным athrow — такой класс
    даунгрейдер GTNHLib при теневом копировании jar терял (CNFE в рантайме).
    Вторая версия падала с VerifyError: расширение catch до Throwable меняет
    тип на входе обработчика, а StackMapTable-фрейм на handler_pc продолжал
    ссылаться на ReflectiveOperationException («Stack map does not match the
    one at exception handler 29»). Поэтому патч дополнительно переписывает
    cp-индекс стекового элемента фрейма обработчика на Throwable.
    """
    patched_classes = 0
    with zipfile.ZipFile(jar_path) as zin:
        infos = zin.infolist()
        changed = {}
        for info in infos:
            if not info.filename.endswith("celeritas/lwjgl/LWJGLServiceProvider.class"):
                continue
            data = zin.read(info.filename)
            if len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
                continue
            cnt, cp, cp_end = _cp_parse(data)

            def utf8_of(idx):
                e = cp.get(idx)
                return e[3] if e and e[0] == 1 else None

            def find_utf8(text):
                tb = text.encode("utf-8")
                for idx, e in cp.items():
                    if e[0] == 1 and e[3] == tb:
                        return idx
                return None

            def find_class(name):
                for idx, e in cp.items():
                    if e[0] == 7 and utf8_of(e[3]) == name.encode("utf-8"):
                        return idx
                return None

            # уже пропатчен? (в CP есть printStackTrace)
            if find_utf8("printStackTrace") is not None:
                continue
            loc = _find_construct_instance_code(data, cp, cnt, cp_end)
            if loc is None:
                continue
            attr_len_off, code_len_off, code_start, code_len, exc_type_off = loc
            code = data[code_start:code_start + code_len]
            if code_len < 2 or code[-1] != 0xBF:  # последний байт — athrow обработчика
                continue
            # handler_pc — за 2 байта до catch_type в exception table
            handler_pc = struct.unpack(">H", data[exc_type_off - 2:exc_type_off])[0]
            if handler_pc + 1 >= code_len or code[handler_pc] != 0x4C:
                # ждём astore_1 в начале обработчика; иначе не трогаем класс
                continue
            # StackMapTable: найти cp-индекс стекового элемента фрейма на
            # handler_pc — после расширения catch он должен указывать на
            # Throwable, иначе верификатор отклонит класс (VerifyError).
            # Фреймов после handler_pc быть не должно: вставка сдвинет их bci.
            frame_cp_off = None
            frames_after = False
            exc_len_off = code_start + code_len
            etlen = struct.unpack(">H", data[exc_len_off:exc_len_off + 2])[0]
            sub_off = exc_len_off + 2 + 8 * etlen
            sacnt = struct.unpack(">H", data[sub_off:sub_off + 2])[0]
            p = sub_off + 2
            smt_body = None
            for _ in range(sacnt):
                an, al = struct.unpack(">HI", data[p:p + 6])
                p += 6
                if utf8_of(an) == b"StackMapTable":
                    smt_body = p
                    break
                p += al
            if smt_body is not None:
                def vti_len(pos):
                    return 3 if data[pos] in (7, 8) else 1

                nframes = struct.unpack(">H", data[smt_body:smt_body + 2])[0]
                q = smt_body + 2
                bci = -1
                for _ in range(nframes):
                    ft = data[q]
                    q += 1
                    stack_pos, nstack = None, 0
                    if ft < 64:
                        delta = ft
                    elif ft < 128:
                        delta = ft - 64
                        stack_pos, nstack = q, 1
                        q += vti_len(q)
                    elif ft == 247:
                        delta = struct.unpack(">H", data[q:q + 2])[0]
                        q += 2
                        stack_pos, nstack = q, 1
                        q += vti_len(q)
                    elif ft < 251:
                        delta = ft - 248
                        q += 2
                    elif ft == 251:
                        delta = struct.unpack(">H", data[q:q + 2])[0]
                        q += 4
                    elif ft < 255:
                        delta = ft - 251
                        for _ in range(ft - 251):
                            q += vti_len(q)
                    else:  # 255: full_frame
                        delta = struct.unpack(">H", data[q:q + 2])[0]
                        q += 2
                        nloc = struct.unpack(">H", data[q:q + 2])[0]
                        q += 2
                        for _ in range(nloc):
                            q += vti_len(q)
                        nstack = struct.unpack(">H", data[q:q + 2])[0]
                        q += 2
                        stack_pos = q
                        for _ in range(nstack):
                            q += vti_len(q)
                    bci = delta if bci < 0 else bci + 1 + delta
                    if bci == handler_pc and stack_pos is not None and nstack == 1 and data[stack_pos] == 7:
                        frame_cp_off = stack_pos + 1
                    elif bci > handler_pc:
                        frames_after = True
            if frame_cp_off is None or frames_after:
                continue

            appended = bytearray()
            next_idx = cnt

            def add_entry(raw):
                nonlocal next_idx
                idx = next_idx
                next_idx += 1
                appended.extend(raw)
                return idx

            def ensure_utf8(text):
                ex = find_utf8(text)
                if ex is not None:
                    return ex
                tb = text.encode("utf-8")
                return add_entry(b"\x01" + struct.pack(">H", len(tb)) + tb)

            def ensure_class(name):
                ex = find_class(name)
                if ex is not None:
                    return ex
                return add_entry(b"\x07" + struct.pack(">H", ensure_utf8(name)))

            def ensure_nat(name, desc):
                ni, di = ensure_utf8(name), ensure_utf8(desc)
                for idx, e in cp.items():
                    if e[0] == 12 and e[3] == (ni, di):
                        return idx
                return add_entry(b"\x0c" + struct.pack(">HH", ni, di))

            def ensure_ref(tag, cls_name, name, desc):
                ci = ensure_class(cls_name)
                ni = ensure_nat(name, desc)
                for idx, e in cp.items():
                    if e[0] == tag and e[3] == (ci, ni):
                        return idx
                return add_entry(bytes([tag]) + struct.pack(">HH", ci, ni))

            throwable_idx = ensure_class("java/lang/Throwable")
            err_field = ensure_ref(9, "java/lang/System", "err", "Ljava/io/PrintStream;")
            pst_method = ensure_ref(10, "java/lang/Throwable", "printStackTrace", "(Ljava/io/PrintStream;)V")
            println_method = ensure_ref(10, "java/io/PrintStream", "println", "(Ljava/lang/String;)V")
            marker_utf8 = ensure_utf8("NTNH-DIAG provider init failed, cause:")
            str_idx = None
            for idx, e in cp.items():
                if e[0] == 8 and e[3] == marker_utf8:
                    str_idx = idx
                    break
            if str_idx is None:
                str_idx = add_entry(b"\x08" + struct.pack(">H", marker_utf8))

            insert = bytearray()
            insert += b"\xb2" + struct.pack(">H", err_field)          # getstatic System.err
            insert += b"\x13" + struct.pack(">H", str_idx)            # ldc_w marker
            insert += b"\xb6" + struct.pack(">H", println_method)     # println(String)
            insert += b"\x2b"                                         # aload_1 (пойманный Throwable)
            insert += b"\xb2" + struct.pack(">H", err_field)          # getstatic System.err
            insert += b"\xb6" + struct.pack(">H", pst_method)         # printStackTrace(PrintStream)

            buf = bytearray(data)
            # 1) catch_type -> Throwable (расширяем перехват) и фрейм
            #    StackMapTable на handler_pc -> Throwable (иначе VerifyError)
            buf[exc_type_off:exc_type_off + 2] = struct.pack(">H", throwable_idx)
            buf[frame_cp_off:frame_cp_off + 2] = struct.pack(">H", throwable_idx)
            # 2) длины Code attr и code_length += len(insert)
            al = struct.unpack(">I", bytes(buf[attr_len_off:attr_len_off + 4]))[0]
            buf[attr_len_off:attr_len_off + 4] = struct.pack(">I", al + len(insert))
            cl = struct.unpack(">I", bytes(buf[code_len_off:code_len_off + 4]))[0]
            buf[code_len_off:code_len_off + 4] = struct.pack(">I", cl + len(insert))
            # 3) вставка в начале обработчика, сразу после astore_1:
            #    печать, затем провал в оригинальный new AssertionError... athrow
            insert_off = code_start + handler_pc + 1
            buf[insert_off:insert_off] = insert
            # 4) дописываем новые CP-записи в конец пула, правим cp_count
            buf[cp_end:cp_end] = appended
            buf[8:10] = struct.pack(">H", next_idx)
            changed[info.filename] = bytes(buf)
            patched_classes += 1
        if not changed:
            return 0
        tmp_path = jar_path + ".tmp-diag"
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in infos:
                zout.writestr(info, changed.get(info.filename, zin.read(info.filename)))
    os.replace(tmp_path, jar_path)
    return patched_classes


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
    ap.add_argument("--profile", choices=sorted(PROFILES), default="balanced",
                    help="профиль производительности телефона: balanced (чуть легче/быстрее, "
                         "по умолчанию), performance (дальность 5, AO off, косметика off), "
                         "maxfps (дальность 4, без мипмапов, максимум FPS)")
    ap.add_argument("--server-name", default="NTNH — сервер друга (Tailscale)",
                    help="имя сервера в списке")
    ap.add_argument("--lowend-zip", default=None,
                    help="заодно собрать NTNH-LowEnd-Fix.zip по этому пути "
                         "(конфиги для слабых телефонов, накатываются поверх установки)")
    args = ap.parse_args()
    pack_version = detect_pack_version()
    prof = PROFILES[args.profile]
    log(f"Версия пака (из modpackversionchecker.cfg): {pack_version}; профиль: {args.profile}")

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
        if name.startswith("GTNH_angelica"):
            try:
                n_patch = patch_angelica_sys_stub(os.path.join(mods_dst, name))
                n_nosupport = patch_lwjgl2_debugsupport_neutralize(os.path.join(mods_dst, name))
                n_stubs = patch_lwjgl_missing_stubs(os.path.join(mods_dst, name))
                n_compat = patch_lwjgl2_lwjgl3_compat(os.path.join(mods_dst, name))
                n_diag = patch_provider_diagnostic(os.path.join(mods_dst, name))
                note(f"Angelica {name}: Sys.is64Bit-заглушка FCL заменена на iconst_1 ({n_patch} коллсайтов); "
                     f"LWJGL2DebugSupport отключён (нет KHRDebugCallback в FCL) ({n_nosupport}); "
                     f"заглушки отсутствующих org.lwjgl-классов ({n_stubs}); "
                     f"LWJGL2->LWJGL3 совместимость sync/caps/backend ({n_compat} классов); "
                     f"диагностика провайдера NTNH-DIAG ({n_diag})")
            except Exception as e:
                skipped.append(f"Angelica-патчи НЕ применены ({e}) — запуск умрёт на LWJGLServiceProvider")
        if name.startswith("curvy_pipes"):
            try:
                n_curvy = patch_curvypipes_native_loader(os.path.join(mods_dst, name))
                note(f"Curvy Pipes {name}: NativeLoader перенесён в java.io.tmpdir ({n_curvy}) — "
                     f"иначе Android запрещает dlopen .so из ./natives на внешней памяти "
                     f"(UnsatisfiedLinkError, FML fatal в PREINIT)")
            except Exception as e:
                skipped.append(f"Curvy Pipes патч НЕ применён ({e})")
        if "Configuration Checker" in name:
            try:
                n_cc = patch_configchecker_dialogs(os.path.join(mods_dst, name))
                note(f"Config Checker {name}: Swing-диалоги о нехватке RAM заглушены ({n_cc}) — "
                     f"на Android модальный JOptionPane не виден и не нажимается, "
                     f"игра висела в PREINIT (лог fml-client-latest)")
            except Exception as e:
                skipped.append(f"Config Checker патч НЕ применён ({e})")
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

    # Патчи под телефон (профиль args.profile, см. PROFILES):
    # Angelica: шрифтовые AA = дорого на мобильном GL.
    patch_text_file(os.path.join(cfg_dst, "angelica.cfg"),
                    [("I:fontAAMode=2", "I:fontAAMode=0")])
    # angelica-options.json правим как JSON (секции quality/advanced/performance/reducer)
    ao_path = os.path.join(cfg_dst, "angelica-options.json")
    try:
        ao = json.load(open(ao_path, encoding="utf-8"))
        for section, kv in prof["angelica"].items():
            ao.setdefault(section, {}).update(kv)
        with open(ao_path, "w", encoding="utf-8") as fh:
            json.dump(ao, fh, indent=2)
    except (OSError, ValueError) as e:
        note(f"WARN: angelica-options.json не пропатчился ({e})")
    # angelica-modules.cfg: GPU compute-culling на GL4ES не поддерживается — только CPU;
    # в performance/maxfps ещё убираем panorama blur-шейдер и режем дистанцию теневых TESR.
    # enableFontRenderer=false: BatchingFontRenderer компилирует fontFilter-шейдер,
    # который на MobileGlues падает в glGetActiveUniform (0 uniforms) — проверено логом
    # Tecno/Mali-G57 (21:33, MobileGlues 2.0.1dev): BLS splash thread -> StackOverflow.
    # Ванильный FontRenderer остаётся, текст рисуется как обычно, только без батчинга.
    # glProfile НЕ трогаем: на устройстве (Tecno/Mali-G57, лог 21:47) ES дал тот же
    # StackOverflow, что и AUTO — круг не в профиле контекста, а в делегации:
    # Lwjgl2GLRenderBackend.fenceSync -> LWJGL3Service.glFenceSync, а его вызов
    # GL32C.glFenceSync GLSMRedirector переписывает обратно в GLSMBuffers.glFenceSync.
    # Лечится только форсированием LWJGL2Service через JVM-аргумент версии
    # (-Dceleritas.lwjglService=...LWJGL2Service) — см. INSTALL.txt и android/README.md.
    mod_patches = [("S:gpuCullingMode=COMPUTE", "S:gpuCullingMode=CPU_ONLY"),
                   ("B:enableFontRenderer=true", "B:enableFontRenderer=false")]
    if args.profile in ("performance", "maxfps", "lowend"):
        mod_patches += [("B:enablePanoramaBlurShader=true", "B:enablePanoramaBlurShader=false"),
                        ("I:shadowTileEntityMaxDistance=32",
                         "I:shadowTileEntityMaxDistance=8" if args.profile == "lowend"
                         else "I:shadowTileEntityMaxDistance=16")]
    patch_text_file(os.path.join(cfg_dst, "angelica-modules.cfg"), mod_patches)
    # BetterLoadingScreen: threadedRendering рендерит сплеш в отдельном потоке с shared
    # GL-контекстом — сам конфиг мода предупреждает, что на Android shared context нет.
    # Именно этот поток первым трогает LWJGLServiceProvider до создания контекста на
    # Client thread (лог Tecno 22:10: NoClassDefFoundError на LWJGL2Service.create()).
    patch_text_file(os.path.join(cfg_dst, "Betterloadingscreen", "betterloadingscreen.cfg"),
                    [("B:threadedRendering=true", "B:threadedRendering=false")])
    # DynamicSurroundings (jar остаётся — серверный handshake не страдает, режем только эффекты):
    # частицы дождя, каналы звука и дальность спец-эффектов — чистый расход CPU/аудио-потоков.
    ds_base = [("I:\"Particle Count Base\"=100", "I:\"Particle Count Base\"=30"),
               ("I:\"Special Effect Range\"=16", "I:\"Special Effect Range\"=10"),
               ("I:\"Number Normal Channels\"=28", "I:\"Number Normal Channels\"=16"),
               ('B:"Enable Biome Sounds"=true', 'B:"Enable Biome Sounds"=false')]
    ds_perf = ds_base + [("B:Enabled=true", "B:Enabled=false"),
                         ('B:"Elevation Haze"=true', 'B:"Elevation Haze"=false'),
                         ("B:Footsteps=true", "B:Footsteps=false"),
                         ('B:"Disable Weather Effects"=false', 'B:"Disable Weather Effects"=true')]
    patch_text_file(os.path.join(cfg_dst, "dsurround", "dsurround.cfg"),
                    ds_perf if args.profile in ("performance", "maxfps", "lowend") else ds_base)
    # SoundFilters: сам мод в своём конфиге предупреждает, что occlusion-фильтр может лагать.
    sf_base = [('B:"Use Occluded Sounds (muting sounds behind solid walls)?"=true',
                'B:"Use Occluded Sounds (muting sounds behind solid walls)?"=false')]
    sf_perf = sf_base + [('B:"Use Low Pass?"=true', 'B:"Use Low Pass?"=false'),
                         ('B:"Use Reverb?"=true', 'B:"Use Reverb?"=false')]
    patch_text_file(os.path.join(cfg_dst, "soundfilters.cfg"),
                    sf_perf if args.profile in ("performance", "maxfps", "lowend") else sf_base)
    # Blur (GUI-шейдер в паузе/меню): на мобильном GL каждый такой проход — боль.
    patch_text_file(os.path.join(cfg_dst, "blur.cfg"),
                    [("I:radius=6", "I:radius=1" if args.profile in ("performance", "maxfps", "lowend") else "I:radius=3")]
                    + ([("I:fadeTime=200", "I:fadeTime=0")] if args.profile in ("performance", "maxfps", "lowend") else []))
    # EntityRenderDistanceExtender: ПК-значение 1.5x гонит лишние сущности в рендер.
    patch_text_file(os.path.join(cfg_dst, "EntityRenderDistanceExtender.cfg"),
                    [('S:"Extended Render Distance Multiplier"=1.5',
                      'S:"Extended Render Distance Multiplier"=0.75'
                      if args.profile in ("performance", "maxfps", "lowend") else
                      'S:"Extended Render Distance Multiplier"=1.0')])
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
        f.write(patch_options(os.path.join(ROOT, "options.txt"), prof["options"]))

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
    prof_res = prof["resolution"]
    install = f"""NTNH PHONE — установка на Android (кратко, полная версия: android/README.md в репозитории)

1) Поставь лаунчер: Fold Craft Launcher (FCL) от FCL-Team с GitHub или Amethyst (преемник PojavLauncher).
2) В лаунчере создай версию: Minecraft 1.7.10 + Forge 1.7.10-10.13.4.1614, Java 8 (встроена в лаунчер).
   Настройки версии: рендерер MobileGlues (Angelica требует OpenGL 3.3 core — GL4ES/Krypton дадут краш 'Angelica requires...'), разрешение {prof_res}, RAM авто или 3-4 ГБ.
3) Распакуй NTNH-Phone.zip ВНУТРЬ папки .minecraft этой версии
   (FCL: .minecraft/versions/<имя версии>/ при изолированной версии, либо общая .minecraft;
    Pojav/Amethyst: Android/data/<package>/files/.minecraft — точнее подскажет лаунчер: «открыть папку игры»).
   Должно получиться: .minecraft/mods/*.jar, .minecraft/config/, .minecraft/options.txt
4) Сервер: адрес в списке серверов уже стоит — {args.server_address} («{args.server_name}»).
   Замени его на реальный: Tailscale-IP компа друга + :25565, либо e4mc-домен (см. android/network.md).
   Tailscale должен быть включён до запуска игры.
5) Настройки ВЕРСИИ (не глобальные!): OpenGL Implementation -> MobileGlues (GL4ES/Krypton не подходят — Angelica нужен GL 3.3 core; в логе должно быть Renderer: MobileGlues).
   Обязательно: строка «JVM аргументы» (не «Аргументы лаунчера» строкой выше — это другое поле!) -> впиши -Dceleritas.lwjglService=org.taumc.celeritas.lwjgl.lwjgl2.LWJGL2Service — иначе StackOverflow в GLSMBuffers.glFenceSync при запуске. В логе должно быть Java argument:, не Minecraft argument:.
   И в config/Betterloadingscreen/betterloadingscreen.cfg: B:threadedRendering=false (в сборке уже выставлено: сплеш-поток без shared GL-контекста на телефоне не нужен).
   Мод Angelica в этой сборке уже пропатчен под FCL (заглушка Sys.is64Bit в LWJGLX) — от тебя ничего не требуется.
6) Первый запуск долгий (200+ модов): 5-15 минут чёрного экрана на слабых телефонах — это нормально.
7) Быстрые обновления БЕЗ переустановки: файл GTNH_angelica-2.2.47.jar (13 МБ) из релиза phone-apk-latest -> в папку версии mods/ с заменой одноимённого файла. Версию в FCL НЕ удаляй и APK заново не качай — настройки версии (MobileGlues, JVM-аргумент) при этом сохраняются.

Состав: full={str(args.full).lower()}, профиль={args.profile}, сервер={args.server_address}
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
    if args.lowend_zip:
        s3 = make_lowend_zip(args.lowend_zip)
        note(f"lowend: {os.path.basename(args.lowend_zip)} {s3/1024:.0f} KB -> {args.lowend_zip}")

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
