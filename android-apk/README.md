# NTNH Phone — один APK-установщик

**Что это:** один APK-файл. Ставишь его на телефон, запускаешь — внутри уже лежат лаунчер FCL
и вся сборка NTNH 2.16.0. Три кнопки:

1. **Шаг 1** — достаёт встроенный FCL и открывает системный установщик (Android запрещает ставить APK молча без рута — это один обязательный тап «Установить» в системном диалоге, дальше всё само).
2. **Шаг 2** — копирует сборку в Загрузки и открывает её в FCL: FCL сам создаёт версию Minecraft 1.7.10 + Forge 1614 из манифеста модпака и ставит моды. Остаётся только подтвердить импорт внутри FCL.
3. **Шаг 3** — запасной путь, если импорт zip не сработал: выбираешь папку `.minecraft` версии через системный picker, установщик сам распаковывает туда моды и конфиги (обходит запрет Android писать в чужие папки легальным SAF-доступом).

⚠️ В настройках **версии** в FCL сразу поставь рендерер **MobileGlues** — строка «OpenGL Implementation» (не GL4ES/Krypton: Angelica требует OpenGL 3.3 core, иначе краш; глобальная настройка не сработает, пока не выставлена настройка версии; VirGL — скачиваемый плагин, не встроен). Проверка — в логе должно быть `Renderer: MobileGlues`.

Дальше — игра как на ПК: сеть по Tailscale/e4mc и сенсорное управление расписаны в `../android/network.md` и `../android/controls.md`.

## Готовый APK
Собирается автоматически GitHub Actions (`.github/workflows/build-phone-apk.yml`) при пуше в эту ветку (профиль balanced) и вручную: *Actions → Build NTNH Phone APK → Run workflow* — при ручном запуске можно выбрать профиль `performance`/`maxfps` (см. `../android/mods-audit.md`).
Скачать готовый файл: релиз **`phone-apk-latest`** этого репозитория (вложенный `NTNH-Phone-Installer.apk`) или артефакт запуска workflow.
Размер ~700 МБ (внутри FCL ~160 МБ + сборка ~540 МБ) — ради «одного файла» это честная цена.

Подпись: CI каждый раз генерирует свежий ключ, поэтому поверх старой версии обновиться нельзя — перед установкой новой сборки просто удали старую («NTNH Phone»), миры и версии в FCL при этом не трогаются.

## Собрать самому (нужны JDK 17 и Android SDK platform 34/build-tools 34)
```bash
git lfs pull
python3 android/build_phone_pack.py
# необязательно, но для полного «одного APK» скачай сюда релизный arm64 APK FCL:
mkdir -p android-apk/assets-src   # -> положи в неё fcl.apk
bash android-apk/build.sh         # -> android-apk/NTNH-Phone-Installer.apk
```

## Как устроено
- `src/com/ntnh/phoneinstaller/MainActivity.java` — весь установщик (только framework API, без AndroidX/Gradle): шаги, MediaStore/Downloads, SAF-копия, прогресс-лог.
- `FileProvider.java` — собственный минимальный ContentProvider вместо AndroidX FileProvider: отдаёт кэш-файл системному установщику.
- `build.sh` — `javac` → `d8` → `aapt2` → вставка payload'а (`assets/pack.zip`, `assets/fcl.apk`) в APK → `zipalign` → `apksigner`.
- Payload `pack.zip` — выход `android/build_phone_pack.py --full`-совместимого FCL-варианта (manifest.json + overrides/); версия пака в манифесте определяется автоматически из `config/modpackversionchecker.cfg`.

## Лицензии
- Fold Craft Launcher — GPL-3.0, распространяется в неизменённом виде: https://github.com/FCL-Team/FoldCraftLauncher (в приложении есть ссылка на страницу релизов).
- Движок внутри FCL (Amethyst/Pojav-семейство) и сама Minecraft Java Edition — их правообладатели; лаунчер качает файлы игры с серверов Mojang сам, в APK игры нет.
