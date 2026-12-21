# Аудит сборки NTNH 2.16.0 под Android (ARM64)

Сборка: Minecraft **1.7.10**, Forge, 173 jar в `mods/` (+ NTNH_HBM из Git LFS, 146 МБ — в git он указатель,
на ПК вытаскивается `git lfs pull`), `config/` 198 МБ (из них 161 МБ — `config/txloader/forceload` со звуками),
ресурспаки 118 МБ. На телефоне всё это займёт ~750–800 МБ в распакованном виде — нужно ≥2 ГБ свободно.

## Нативки (моды с .dll/.so внутри jar) — проверка по содержимому
| Мод | Нативки внутри | Android ARM64 |
|---|---|---|
| OpenComputers (GTNH) | есть `libjnlua52/53/54-linux-aarch64.so` | ✅ заработает |
| e4mc-retro | есть `lib...quiche_linux_aarch_64.so` | ✅ (нужен только хосту) |
| Curvy Pipes | есть `NativeLoader-aarch64.so` | ✅ (с телефонным патчем: `NativeLoader` извлекает `.so` в `java.io.tmpdir` вместо `./natives` — Android запрещает dlopen с внешней памяти, `UnsatisfiedLinkError` ронял загрузку в PREINIT, лог KuWGBSK; плюс сама `.so` в jar оказалась glibc-сборкой с `DT_NEEDED libc.so.6` — Bionic её не грузит, патчер подменяет запись на Android-пересборку из `android/native/shim.c`, лог 7fbsQAY) |
| GuideNH (JNA) | есть `linux-aarch64/libjnidispatch.so` | ✅ |
| Config Checker Mod (concheckrmd) | нет | ✅ (с телефонным патчем: модальные Swing-диалоги о нехватке RAM в `preInit` заглушены — на Android `JOptionPane` не виден/не нажимается, игра висела на 18% загрузки, лог fml-client-latest) |
| MineMoticon | есть `natives/linux-arm64/libfreetype-jni.so` | ✅ |
| CraftPresence | junixsocket: только amd64-Linux + aarch64-Mac | ❌ **выключен в телефонной сборке** (Discord RPC на телефоне не нужен) |
| Opis (mapless) | только x86_64 epoll `.so` | ⚠️ первый подозреваемый при краше натива; отключается первым делом |

Windows-DLL в корне исходной сборки (`OpenComputersMod-...-windows-x86_64.dll`, `natives/NativeLoader-x64.dll`)
на Android бесполезны — в телефонный пак не копируются; jar'ы выше сами несут ARM-версии.

## Что меняет сборщик (`build_phone_pack.py`) относительно ПК
- **options.txt**: renderDistance 12→**7**, maxFps 160→**60**, графика **fast**, облака **off**,
  мипмапы 4→**2**, частицы→decreased, GUI-scale→авто, fullscreen/touchscreen→**off**
  (клавиши `key_*` не трогаются — их эмулируют сенсорные кнопки лаунчера).
- **Angelica**: `fontAAMode 2→0` (MSAA шрифтов дорог на мобильном GL), потоки чанков `0→2`,
  `biome_blend_radius 3→1`. Сам Angelica/Celeritas оставляем — без него на мобильных рендерерах будет хуже. Дополнительно: `enableFontRenderer=false` в angelica-modules.cfg — батчер шрифтов Angelica компилирует fontFilter-шейдер, который на MobileGlues падает в glGetActiveUniform (проверено логом Tecno/Mali-G57); без батчинга текст рисует ванильный FontRenderer, визуально почти без разницы. Туда же: `StackOverflowError` в `GLSMBuffers.glFenceSync` на MobileGlues — известный круг `LWJGL3Service` ↔ `Lwjgl2GLRenderBackend` (вызов `GL32C.glFenceSync` редиректор возвращает в GLSM); лечится JVM-аргументом версии `-Dceleritas.lwjglService=org.taumc.celeritas.lwjgl.lwjgl2.LWJGL2Service`, а не `glProfile=ES` (на устройстве ES не помог). Следом на устройстве вскрылся второй слой: с LWJGL2Service инициализация `LWJGLServiceProvider` умирала на `Pointer.<clinit>` — FCL подменяет LWJGL2 на lwjglx (lwjgl3ify), где `org.lwjgl.Sys.is64Bit()` — заглушка с `UnsupportedOperationException`; сборщик телефонной сборки патчит вызовы `Sys.is64Bit()` в Angelica на `iconst_1`, отключает `LWJGL2DebugSupport` в `LWJGL2Service` (null + заглушки методов) и добавляет заглушки отсутствующих в FCL `org.lwjgl.opengl.APPLEVertexArrayObject`/`EXTGpuShader4` (NTNH-DIAG по логам Tecno 23:33/23:40/23:52: `<clinit>` LWJGL2Service падал на отсутствующем `KHRDebugCallback$Handler`, а перепривязка на `org.lwjglx/*` — на отсутствующем `org.lwjglx.opengl.GLContext`: пространства `org.lwjglx.*` в рантайме FCL нет, классы живут под `org.lwjgl.*`; состав сверен по `app_runtime/lwjgl/3.3.3` из FoldCraftLauncher) (логи Tecno/Mali-G57 22:09/22:15). Следующий слой (лог 00:03): игра доходит до перезагрузки ресурсов, но на отрисовке экрана загрузки падает `NoSuchMethodError: GL32.glFenceSync(II)Lorg/lwjgl/opengl/GLSync;` (`GlStreamingRing` → `GLSMBuffers.glFenceSync` → `LWJGL2Service`): sync-методы LWJGL3 принимают `long`, а не объект `GLSync`. Полная сверка на уровне членов всех классов LWJGL2-пути с jar'ами FCL нашла целый пакет таких же расхождений, которые вылезли бы следующими крашами; все починены одним патчем сборщика `patch_lwjgl2_lwjgl3_compat`: sync-методы LWJGL2Service заменены на безопасные заглушки (в этом бэкенде sync и так «всегда готово» — `GlFence.isCompleted` смотрит `buffer[0]==1`), чтения отсутствующих полей `ContextCapabilities.OpenGL45`/`GL_ARB_direct_state_access` заменены на `false`, в backend переименованы вызовы (`glTexParameter*`, `GL30.glGetInteger(II)I`→`glGetIntegeri`, `GL15.glGetQuery*`, DSA `glTextureParameteriv`), `issueDrawElements` с ByteBuffer переписан на скалярный LWJGL3-вызов с `MemoryUtil.memAddress`, debug-output методы backend нейтрализованы, ковариантные `PointerBuffer.flip()/position(I)` переписаны на `CustomBuffer`-версии, EXT timer-query переименован в `glGetQueryObjectui64EXT`. После патча живых расхождений на LWJGL2-пути не осталось (проверено сканом по 127 классам против состава FCL).
- **DefaultServerList**: `useURL=false` + одна строка твоего сервера (иначе мод сам подтянет
  официальные NTNH-серверы и затрет твой).
- **Lite-режим (по умолчанию)**: без CraftPresence, без `Galacticraft-Music.zip` (16 МБ),
  без ПК-шейдеров BSL/BountifulStars, без кэшей (`minemoticon/cache`, `*.cache`), без Xaero-данных ПК.
  Полная копия как на ПК: `--full`.

## Не трогаем специально
- `config/txloader/**` (161 МБ звуков) и `config/betterquesting/**` (17 МБ квестов) — это контент пака.
  Если на телефоне тесно: `Galacticraft-Music.zip` и ogg из txloader можно удалить руками — игра не упадёт,
  пропадут только звуки меню/квестов.
- Ресурспаки: в `options.txt` список `resourcePacks:[]` пустой (как на ПК) — NTNH-пак и так моды красит;
  Guide Pack включится сам через GuideNH/first-join, остальные — по желанию в настройках.

## Если крашится на телефоне — отключать в этом порядке (переименовать jar в `.jar.disabled`)
1. `GTNH_Opis-1.5.0-mapless.jar` — нет ARM-нативки epoll.
2. `CraftPresence-...` — уже выключен сборщиком; вернётся только с `--full`.
3. `fastcraft-1.25.jar` + `angelicafastcraftcompat` — пара «FastCraft поверх Angelica» капризна на GL4ES;
   на ПК работает, на другом рендерере может сыпать артефакты.
4. `DynamicSurroundings`, `SoundFilters` — чистые Java, но тяжёлые по памяти; выключение даёт запас.
5. Только потом смотреть рендерер (MobileGlues → VirGL → Zink; GL4ES/Krypton с Angelica не живут — нужен GL 3.3 core, см. android/README.md, раздел про краш OpenGL 3.3).

## Профили производительности (--profile в сборщике)
| | balanced (в APK по умолчанию) | performance | maxfps |
|---|---|---|---|
| Дальность / мипмапы / AO / частицы | 6 / 1 / fast / minimal | 5 / 1 / off / minimal | 4 / 0 / off / minimal |
| Текстуры (Angelica) | без анизотропки, блендинг FAST | фильтр NONE | фильтр NONE |
| Потоки чанков | 2 | 4 | 4 |
| DynamicSurroundings / SoundFilters / Blur | облегчены (частицы 30, каналы 16, без biome-звуков и occlusion-фильтра, blur r3) | почти всё выключено | почти всё выключено |
| Сущности | множитель 1.0x | 0.75x | 0.75x |
| Рекомендуемое разрешение в лаунчере | 60% | 50% | 40–50% |

Важно: jar'ы косметических модов **не удаляются** ни в одном профиле — режутся только их конфиги,
поэтому серверный handshake и версия пака (modpackversionchecker) не страдают.
Enum-значения Angelica (WITHOUT_ANISOTROPY/NONE/DIRECT/BUFFER_SUB_DATA/FAST/VANILLA) сверены
с jar'ом, а `gpuCullingMode=COMPUTE` из ПК-конфига заменён на CPU_ONLY — compute-culling на GL4ES не работает.
В APK, который собирается кнопкой Actions → *Run workflow*, профиль можно выбрать прямо при запуске.

## Требования к телефону (честно)
- Android 8+, **ARM64** (почти все современные), **6+ ГБ RAM** — рекомендуется;
  4 ГБ заведут пак на минималках (рендер 50%, distance 5–6, RAM в лаунчере 2.5–3 ГБ), но ждать загрузку долго.
- Первый запуск: 2–15 минут чёрного экрана — нормально для 173 модов на мобильном CPU. Не убийвай процесс раньше.
- Шейдеры (BSL) не включены: на VirGL/Zink/MobileGlues могут ожить на флагмане, на GL4ES — нет (да и самого Angelica на GL4ES нет). Это осознанный компромисс.
