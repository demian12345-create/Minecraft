# NTNH на телефоне (Android) — как поставить эту сборку и играть как на ПК

Твоя сборка опознана: **NTNH 2.16.0, Minecraft 1.7.10, Forge**, 173 мода. Телефону нужен
не «порт мода», а лаунчер, который гоняет настоящую Java-версию на Android — такие форки существуют,
и твоя папка `.minecraft` (mods/config/ресурспаки) переезжает в них почти как есть.
Единственная работа — выкинуть Windows-хлам, ужать настройки графики и завести сеть.

## 1. Какой лаунчер-форк брать
| Лаунчер | Что это | Для тебя |
|---|---|---|
| **Fold Craft Launcher (FCL)** — `github.com/FCL-Team/FoldCraftLauncher` | HMCL-ядро + движок Pojav/Amethyst; Java 8/17/21 встроены, Forge ставится в один тап, есть менеджер модов и импорт модпаков | ✅ **основной вариант**: твой пак — Forge 1.7.10, Java 8 внутри, версия изолируется папкой |
| **Amethyst** — `github.com/AngelAuraMC/Amethyst-Android` | прямой наследник архивированного PojavLauncher, тот же движок | запасной, если FCL на твоём телефоне капризничает |
| PojavLauncher (оригинал) | архивирован в 2025, репозиторий read-only | не ставь свежий APK со сторонних сайтов — бери Amethyst/FCL |
| Zalith Launcher 2 / MojoLauncher | тот же движок, другие оболочки | годятся, но FCL удобнее именно для модпаков |

Всё это — бесплатные APK с GitHub (не с Play Маркета), Android 8+, нужен телефон **ARM64 с 6+ ГБ RAM**
(4 ГБ — на минималках, см. `mods-audit.md`). iPhone официального пути не имеет.

## Самый простой способ — один APK
Файл **`NTNH Phone`** (раздел Releases → `phone-apk-latest`, либо собирается из `android-apk/`):
ставишь APK на телефон, запускаешь, жмёшь «Шаг 1» (ставится FCL) и «Шаг 2» (сборка ставится в FCL сама).
Подробности и сборка из исходников — [`android-apk/README.md`](../android-apk/README.md).

## 2. Собрать телефонный пак (на ПК, 1 минута)
```bash
git lfs pull                                   # 1 раз: вытащить NTNH_HBM-*.jar (146 МБ из LFS)
python android/build_phone_pack.py             # телефонная (lite) версия по умолчанию
# python android/build_phone_pack.py --profile performance   # сильнее режем нагрузку (и FPS-выше): дальность 5, AO off, косметика off
# python android/build_phone_pack.py --full    # полная копия как на ПК
# python android/build_phone_pack.py --server-address 100.101.22.33:25565   # сразу твой сервер
```
На выходе в `dist-phone/`:
- **`NTNH-Phone.zip`** — содержимое `.minecraft` (mods/config/…). Основной путь установки.
- **`NTNH-Phone-FCL.zip`** — вариант для импорта модпака прямо в FCL (manifest.json + overrides/).
  Если твой FCL его не примет — не беда, пользуйся первым способом ниже, он универсален.
- `BUILD_REPORT.txt` — что вошло/выкинуто и почему.

Сборщик сам: выкидывает Windows-DLL и CraftPresence (нет ARM-нативки), патчит `options.txt`
(дальность 7, 60 FPS, fast-графика), Angelica и список серверов, генерит `servers.dat`.
Если HBM-jar ещё указатель LFS — сборщик честно напишет об этом и положит `MISSING_HBM_README.txt`

## 3. Поставить на телефон
### FCL (рекомендуется)
1. Поставь APK с GitHub FCL-Team (ARM64-версия, если лаунчер предложит выбор).
2. При первом запуске установи рантаймы → выбери **Java 8** (для 1.7.10 нужен именно он).
3. Создай версию: **Minecraft 1.7.10 → Forge 10.13.4.1614**. В настройках версии:
   рендерер **MobileGlues** (Angelica требует OpenGL 3.3 core: GL4ES и Krypton дают краш «Angelica requires an OpenGL 3.3 core profile» — проверено логом Tecno/Mali-G57; запасной вариант Zink), разрешение **60%**, память — авто или 3–4 ГБ, аккаунт — локальный ник
   (для LAN/e4mc лицензия не нужна; для онлайн-сервера с `online-mode=true` — Microsoft-аккаунт с Java).
4. **Импорт пака, способ А (через FCL):** открой `NTNH-Phone-FCL.zip` в файловом менеджере → FCL предложит установить модпак → согласиться.
   **Способ Б (руками, надёжнее):** распакуй `NTNH-Phone.zip` в папку игры версии
   (`.../FCL/.minecraft/versions/<имя версии>/` при изолированной версии, либо в общую `.minecraft` —
   точный путь FCL пишет в «Настройки версии → Папка игры»). Внутри должно выйти:
   `.minecraft/mods/*.jar`, `.minecraft/config/`, `.minecraft/options.txt`.
5. Запуск. Первый старт долгий (2–15 мин чёрного экрана) — **нормально**, 173 мода на мобильном CPU так грузятся.
   Чёрный экран дольше и дальше не идёт → понизь разрешение (по одному параметру за раз).
   ⚠️ Краш в логе «Angelica requires an OpenGL 3.3 core profile context» — это НЕ поломка сборки,
   а неподходящий рендерер: GL4ES (GLES2) и Krypton (отдаёт только GL 3.1) контекст 3.3 core не дают.
   Лечится в настройках версии FCL: рендерер **MobileGlues** → если чёрный экран, **Zink**.
   ⚠️ Ловушка выбора: рендерер есть и в глобальных настройках, и отдельно у версии — работает **настройка версии**
   (строка «OpenGL Implementation» на странице настроек версии NTNH Phone, группа Render). Сменил глобально,
   а в логе всё ещё «Renderer: Krypton Wrapper» — значит, менял не там. После правильного выбора в шапке лога
   должно быть `Renderer: MobileGlues`. VirGL в FCL 1.3.5.x не встроен — это скачиваемый плагин-рендерер
   (кнопка установки в той же строке настроек), ставить его нужно только если MobileGlues не взлетит.
   Если с MobileGlues игра доходит до загрузки ресурсов и падает в логе на
   `Failed to compile VERTEX shader for program fontFilter.vsh` / `glGetActiveUniform ... 0` —
   это батчер шрифтов Angelica не дружит с MobileGlues: в `config/angelica-modules.cfg` поставь
   `B:enableFontRenderer=false` (в телефонной сборке это уже сделано сборщиком).
   Если с MobileGlues игра доходит до «Sound engine started» и падает с
   `StackOverflowError` в `GLSMBuffers.glFenceSync` — это замкнутая делегация
   `LWJGL3Service.glFenceSync` ↔ `Lwjgl2GLRenderBackend.fenceSync` ↔ `GLSMBuffers.glFenceSync`:
   вызов `GL32C.glFenceSync` у LWJGL3Service переписывается обратно в GLSM. Профиль контекста
   не при чём (проверено на Tecno/Mali-G57: `S:glProfile=ES` дал в точности тот же лог, что и `AUTO`).
   Лечение: в настройках **версии** строка «JVM аргументы» →
   `-Dceleritas.lwjglService=org.taumc.celeritas.lwjgl.lwjgl2.LWJGL2Service` (без кавычек; если там уже
   что-то есть — допиши в конец через пробел). Свойство читает `LWJGLServiceProvider` прямо из жара Angelica,
   LWJGL2Service ходит через LWJGL2-совместимый слой FCL (lwjglx) и круг рвётся. В новом логе аргумент
   должен попасть в список `Java argument:`. ⚠️ Ловушка: строкой выше есть «Аргументы лаунчера» — это
   ДРУГОЕ поле, туда `-D...` попадать нельзя (в логе окажется `Minecraft argument:` после `--height` и просто
   проигнорируется — проверено логом Tecno 21:52, краш был тот же). Если вписал не туда — сотри из
   «Аргументы лаунчера» и впиши в «JVM аргументы».
   С этим аргументом круг рвётся (проверено на устройстве: лог стал короче, GLSM инициализируется,
backend выбирается OpenGL (LWJGL2)), но всплывал следующий слой:
`NoClassDefFoundError: Could not initialize class org.taumc.celeritas.lwjgl.LWJGLServiceProvider`
в `ShaderLoader.useLegacyGlsl:41` (логи Tecno 22:09 и 22:15). Корень найден в исходниках lwjgl3ify:
в FCL рантайм LWJGL2 подменён на lwjglx, где `org.lwjgl.Sys` — сгенерированная заглушка,
и `Sys.is64Bit()` всегда бросает `UnsupportedOperationException`. Её вызывает `Pointer.<clinit>`
(POINTER_SIZE) из LWJGL2Service, поэтому инициализация провайдера умирает на первом же доступе.
Отдельный поток BetterLoadingScreen тут ни при чём (проверено: с `threadedRendering=false` краш
байт-в-байт тот же). Лечение уже в сборке: сборщик при копировании Angelica заменяет вызовы
`Sys.is64Bit()` в `celeritas/lwjgl/lwjgl2/memory/Pointer.class` на `iconst_1` (на arm64 всегда true).
Если собираешь вручную из сырого жара — тот же патч надо применить самому, иначе игра будет
падать на этом месте, что бы ты ни крутил в конфигах.
Проверка на устройстве (лог 22:47) показала, что одного Sys-патча мало: `GLContext.getCapabilities()`
в `LWJGL2Service.create()` тоже бьётся в заглушку `org.lwjgl.opengl.GLContext` — трансформер lwjgl3ify
не переписывает классы самого Celeritas (Angelica даунгрейдится JVM Downgrader-ом мимо его пайплайна),
а настоящий `org.lwjglx.opengl.GLContext` null никогда не возвращает. (Попытка перепривязки
`GLContext`/`ContextCapabilities` на lwjglx-варианты оказалась неверным направлением — см. ниже.)
Диагностика `NTNH-DIAG`
(логи 23:33/23:40) показала: этого мало — `<clinit>` у `LWJGL2Service` падал на отсутствующем в рантайме
FCL классе `org.lwjgl.opengl.KHRDebugCallback$Handler` (в lwjqlx-совместимости FCL такого вложенного
типа нет ни под каким именем; проверено по составу `app_runtime/lwjgl/3.3.3` из репозитория
FoldCraftLauncher). Перепривязка на `org/lwjglx/*` оказалась неверным направлением (лог 23:52:
`ClassNotFoundException: org.lwjglx.opengl.GLContext` в `create()`) — пространства имён `org.lwjglx.*`
в рантайме FCL нет, рабочие классы живут под `org.lwjgl.*` (lwjgl-lwjglx.jar + LWJGL3), поэтому
ссылки lwjgl2-классов оставлены как есть. Сборщик теперь: (1) отключает `LWJGL2DebugSupport`
в `LWJGL2Service` (поле = null, методы debug-колбэков — заглушки: класс не загружается вообще);
(2) добавляет заглушки двух отсутствующих в FCL классов `org.lwjgl.opengl.APPLEVertexArrayObject`/
`EXTGpuShader4` (нужны enum-пробам режимов в `create()`).
Следующий слой (лог 00:03) оказался уже не про загрузку классов, а про сигнатуры методов: игра
дошла до перезагрузки ресурсов и отрисовки экрана загрузки, но на первом же стриминговом draw
упала с `NoSuchMethodError: org.lwjgl.opengl.GL32.glFenceSync(II)Lorg/lwjgl/opengl/GLSync;`
(`LWJGL2Service.glFenceSync` ← `GlStreamingRing`). В LWJGL3 sync-методы `GL32` принимают/возвращают
`long`, а LWJGL2-вариант с объектом `GLSync` в рантайме FCL отсутствует. Полная сверка на уровне
членов всех классов LWJGL2-пути с jar'ами FCL (`app_runtime/lwjgl/3.3.3`) нашла целый пакет таких
же расхождений, каждое из которых вылезло бы отдельным крашем позже. Все они лечатся одним патчем
сборщика `patch_lwjgl2_lwjgl3_compat`: sync-методы `LWJGL2Service` заменены на безопасные заглушки
(в этом бэкенде fence и так фактически «всегда готово»: `GlFence.isCompleted` смотрит
`buffer[0]==1`, а хвост `glGetSynci` всегда пишет единицу); чтения отсутствующих в LWJGL3 полей
`ContextCapabilities.OpenGL45` и `.GL_ARB_direct_state_access` заменены на `false` (DSA-пути
Angelica не включатся); в `Lwjgl2GLRenderBackend` переименованы вызовы на LWJGL3-имена
(`glTexParameterfv/iv`, `GL30.glGetInteger(II)I`→`glGetIntegeri`, `GL15.glGetQueryi`,
`glGetQueryObjectuiv`, DSA `glTextureParameteriv`), `issueDrawElements` с `ByteBuffer` переписан
на скалярный `glDrawElements(IIIJ)` с адресом из `MemoryUtil.memAddress`, методы debug-output
нейтрализованы в `return 0` (классов KHR/ARB/AMD debug-callback в FCL нет, а зовёт их только
`GLDebug`); ковариантные `PointerBuffer.flip()`/`position(I)` в memory-классах переписаны на
`CustomBuffer`-версии LWJGL3; EXT-режим таймеров переименован в `glGetQueryObjectui64EXT`.
Проверка сканом после патча: живых расхождений с классами FCL на LWJGL2-пути не осталось.
Диагностика `NTNH-DIAG` в jar оставлена как страховка:
если провайдер всё равно упадёт, полный стек причины печатается в System.err и попадает в обычный
лог (раньше его глушил BackendManager в debug).
Вторичный `NullPointerException` в `bettercrashes.GuiProblemScreen.getUnsupportedMods` после этого —
   не причина, а BetterCrashes сам падает, пытаясь показать экран ошибки.

#### Быстрое обновление без переустановки (важно!)

Версию в лаунчере **удалять не нужно**, и APK на 880 МБ заново качать не нужно. Мелкие патчи
приезжают отдельным файлом в том же релизе `phone-apk-latest`:

1. Скачай с телефона только `GTNH_angelica-2.2.47.jar` (13 МБ) из релиза.
2. В файловом менеджере перенеси его из Downloads в папку модов версии:
   `FCL/.minecraft/versions/NTNH Phone/mods/` — с заменой одноимённого файла.
3. Запускай как обычно. Настройки версии (MobileGlues, JVM-аргумент) на месте — переустановка
   их сбрасывала именно потому, что версия удалялась и создавалась заново.

Полная переустановка через установщик нужна только при смене самой сборки целиком.

#### LowEnd-фикc для слабых телефонов (3–4 ГБ RAM)

`NTNH-LowEnd-Fix.zip` в том же релизе — архив только с конфигами (профиль
`lowend` в сборщике): дальность 4, без мипмапов/AO/теней сущностей,
DynamicSurroundings и звуковые фильтры выключены, Angelica в лёгком пресете.
Накатывается поверх обычной установки: в папке версии переименуй `config` →
`config-backup` и `options.txt` → `options.txt.bak`, распакуй зип с заменой.
Откат — вернуть бэкап обратно. Моды (jar) не трогаем: их отключение сервер
не простит. Рендерер и выделение памяти — настройки FCL на самом устройстве
(на Adreno сравнить MobileGlues и Zink; память игре 1536–1792 МБ), подробности —
в `README-LOWEND.txt` внутри архива.

### Amethyst
1. APK с GitHub AngelAuraMC, создай профиль 1.7.10 + Forge (автоустановщик в лаунчере).
2. Распакуй `NTNH-Phone.zip` в `.minecraft` профиля (Android 11+: `Android/data/<package>/files/.minecraft` —
   если папка не видна, включи показ скрытых файлов в файловом менеджере; лаунчер также подсвечивает путь в настройках профиля).
3. Дальше как в FCL: Java 8, MobileGlues, 60%, долгая первая загрузка.

## 4. Подключиться к твоему серверу с телефона
Подробно — **[`network.md`](network.md)**. Коротко:
- e4mc («porthole») у тебя уже работает и телефону доп. приложений не надо: тот же домен в «Прямое подключение».
- Рекомендуем **Tailscale**: ПК-хост + телефон в одной сети, адрес `100.x.x.x:25565` не меняется,
  работает за CGNAT. В телефонной сборке адрес уже вписан заглушкой — замени цифры на свой IP ПК
  (один раз в игре: Изменить сервер). Сборщик с `--server-address` вписывает всё сам.

## 5. Управление
Схема сенсорных кнопок (джойстик, ЛКМ/ПКМ, прыжок, инвентарь, квестбук на `` ` ``, NEI на F/R)
и виртуальная мышь для меню — в **[`controls.md`](controls.md)**. Настраивается один раз в лаунчере.

## 6. Если что-то падает
По порядку из `mods-audit.md`: Opis → FastCraft → рендерер → разрешение/RAM.
Крашлог лаунчера и `crash-reports/` в папке версии — оттуда обычно виден виноватый мод.

---
Файлы в этой папке: `README.md` (ты здесь) · `build_phone_pack.py` (сборщик) · `network.md` (сервер с телефона) ·
`controls.md` (кнопки) · `mods-audit.md` (что выключено и почему) · `phone-options.txt` (пресет графики, для ручной копии).
