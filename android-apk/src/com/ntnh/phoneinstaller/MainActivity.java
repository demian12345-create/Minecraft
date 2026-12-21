package com.ntnh.phoneinstaller;

import android.Manifest;
import android.app.Activity;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.DocumentsContract;
import android.provider.MediaStore;
import android.provider.Settings;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * NTNH Phone Installer — one-APK installer for the NTNH 2.16.0 (MC 1.7.10 Forge) phone pack.
 *
 * Bundled assets (inserted into the APK at build time by build.sh):
 *   assets/pack.zip — NTNH-Phone-FCL.zip (manifest.json + overrides/mods|config|...)
 *   assets/fcl.apk  — unmodified Fold Craft Launcher release APK (GPL-3.0, FCL-Team)
 *
 * Flow: install FCL (system installer dialog) -> extract pack.zip to Downloads and
 * open it with FCL's registered application/zip import handler (FCL creates the
 * 1.7.10+Forge version from the modpack manifest itself) -> play.
 * Fallback: SAF folder picker -> copy .minecraft contents manually.
 * Android forbids fully silent installs without root, so the system/FCL
 * confirmation taps are the minimum possible. See android-apk/README.md.
 */
public class MainActivity extends Activity {
    private static final String FCL_PKG = "com.tungsten.fcl";
    private static final String[] LAUNCHER_PKGS = {
            FCL_PKG, "net.kdt.pojavlauncher", "net.angelauramc.amethyst", "com.amethyst.android"
    };
    private static final String PACK_NAME = "NTNH-Phone-FCL.zip";
    private static final String FCL_RELEASES = "https://github.com/FCL-Team/FoldCraftLauncher/releases";
    private static final int REQ_WRITE = 42;
    private static final int REQ_TREE = 43;

    private TextView logView;
    private TextView statusView;
    private Button btnLauncher;
    private Button btnPack;
    private Button btnManual;
    private ProgressBar progress;
    private volatile boolean busy = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        buildUi();
    }

    @Override
    protected void onResume() {
        super.onResume();
        refreshStatus();
    }

    // ---------------------------------------------------------------- UI
    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (16 * getResources().getDisplayMetrics().density);
        root.setPadding(pad, pad, pad, pad);
        root.setBackgroundColor(Color.rgb(24, 26, 32));

        TextView title = new TextView(this);
        title.setText("NTNH Phone \u2014 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u0449\u0438\u043a");
        title.setTextColor(Color.WHITE);
        title.setTextSize(22);
        root.addView(title);

        TextView sub = new TextView(this);
        sub.setText("\u0421\u0431\u043e\u0440\u043a\u0430 NTNH 2.16.0 (Minecraft 1.7.10 Forge) \u043d\u0430 \u0442\u0435\u043b\u0435\u0444\u043e\u043d. "
                + "\u0412\u0441\u0451 \u0432\u043d\u0443\u0442\u0440\u0438 \u044d\u0442\u043e\u0433\u043e APK: \u0436\u043c\u0438 \u043a\u043d\u043e\u043f\u043a\u0438 \u043f\u043e \u043f\u043e\u0440\u0430\u0433\u0430\u043c \u043d\u0438\u0436\u0435. "
                + "\u0421\u0438\u0441\u0442\u0435\u043c\u0430 \u043f\u043e\u043a\u0430\u0436\u0435\u0442 \u043f\u0430\u0440\u0443 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u0435 \u2014 \u044d\u0442\u043e \u0442\u0440\u0435\u0431\u0443\u0435\u0442 \u0410\u043d\u0434\u0440\u043e\u0438\u0434, \u0431\u0435\u0437 \u043d\u0438\u0445 \u043d\u0438\u043a\u0430\u043a.");
        sub.setTextColor(Color.rgb(200, 205, 215));
        sub.setTextSize(14);
        root.addView(sub);

        statusView = new TextView(this);
        statusView.setTextColor(Color.rgb(140, 220, 160));
        statusView.setTextSize(15);
        root.addView(statusView);

        btnLauncher = bigButton("\u0428\u0430\u0433 1 \u2022 \u0423\u0441\u0442\u0430\u043d\u043e\u0432\u0438\u0442\u044c \u043b\u0430\u0443\u043d\u0447\u0435\u0440 FCL");
        btnLauncher.setOnClickListener(v -> onLauncherClicked());
        root.addView(btnLauncher);

        btnPack = bigButton("\u0428\u0430\u0433 2 \u2022 \u0423\u0441\u0442\u0430\u043d\u043e\u0432\u0438\u0442\u044c \u0441\u0431\u043e\u0440\u043a\u0443 NTNH (\u0434\u043b\u044f \u0438\u0433\u0440\u044b)");
        btnPack.setOnClickListener(v -> onPackClicked());
        root.addView(btnPack);

        btnManual = bigButton("\u0428\u0430\u0433 3 \u2022 \u0415\u0441\u043b\u0438 \u0438\u043c\u043f\u043e\u0440\u0442 \u043d\u0435 \u0441\u0440\u0430\u0431\u043e\u0442\u0430\u043b \u2014 \u0440\u0432\u0447\u043d\u0430\u044f \u0440\u0430\u0441\u043f\u0430\u043a\u043e\u0432\u043a\u0430");
        btnManual.setOnClickListener(v -> onManualClicked());
        root.addView(btnManual);

        Button btnOpen = smallButton("\u041e\u0442\u043a\u0440\u044b\u0442\u044c FCL");
        btnOpen.setOnClickListener(v -> openLauncher());
        root.addView(btnOpen);

        Button btnTs = smallButton("\u0422\u0435\u043b\u0435\u0444\u043e\u043d\u0443: \u043f\u043e\u0441\u0442\u0430\u0432\u0438\u0442\u044c Tailscale (\u0434\u043b\u044f \u0441\u0435\u0440\u0432\u0435\u0440\u0430 \u0441 \u0434\u0440\u0443\u0433\u043e\u043c)");
        btnTs.setOnClickListener(v -> openUrl("https://play.google.com/store/apps/details?id=com.tailscale.ipn"));
        root.addView(btnTs);

        progress = new ProgressBar(this);
        progress.setIndeterminate(true);
        progress.setVisibility(ProgressBar.GONE);
        root.addView(progress);

        logView = new TextView(this);
        logView.setTextColor(Color.rgb(180, 190, 205));
        logView.setTextSize(13);
        logView.setTypeface(android.graphics.Typeface.MONOSPACE);

        ScrollView scroll = new ScrollView(this);
        scroll.addView(logView);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f);
        scroll.setLayoutParams(lp);
        root.addView(scroll);

        TextView help = new TextView(this);
        help.setText("\u041f\u043e\u0441\u043b\u0435 \u0448\u0430\u0433\u0430 2 FCL \u0441\u0430\u043c \u0441\u043e\u0437\u0434\u0430\u0441\u0442 \u0432\u0435\u0440\u0441\u0438\u044e 1.7.10+Forge \u0438 \u043f\u043e\u0441\u0442\u0430\u0432\u0438\u0442 \u0441\u0431\u043e\u0440\u043a\u0443. "
                + "\u041f\u0435\u0440\u0432\u044b\u0439 \u0437\u0430\u043f\u0443\u0441\u043a 2\u201315 \u043c\u0438\u043d \u0447\u0451\u0440\u043d\u043e\u0433\u043e \u044d\u043a\u0440\u0430\u043d\u0430 \u2014 \u043d\u043e\u0440\u043c\u0430\u043b\u044c\u043d\u043e. "
                + "\u0421\u0435\u0440\u0432\u0435\u0440: \u0432\u043a\u043b\u044e\u0447\u0438 Tailscale \u0438 \u0437\u0430\u0439\u0434\u0438 \u043f\u043e \u0430\u0434\u0440\u0435\u0441\u0443 100.x.x.x:25565 (\u043e\u0434\u0438\u043d \u0441\u0435\u0440\u0432\u0435\u0440\u043d\u044b\u0445 \u0443\u0436\u0435 \u0432 \u0441\u043f\u0438\u0441\u043a\u0435 \u2014 \u0437\u0430\u043c\u0435\u043d\u0438 \u0446\u0438\u0444\u0440\u044b \u043d\u0430 \u0420\u0435\u0430\u043b\u044c\u043d\u044b\u0439 IP \u043a\u043e\u043c\u043f\u0430). "
                + "\u0421\u043e\u0441\u0442\u0430\u0432\u0438\u0441\u044c \u2014 \u043f\u043e\u0434\u0440\u043e\u0434\u0438\u0442\u0435 \u043d\u0430 android/README.md \u0438 android/network.md \u0432 \u0440\u0435\u043f\u043e\u0437\u0438\u0442\u043e\u0440\u0438\u0438.");
        help.setTextColor(Color.rgb(160, 170, 185));
        help.setTextSize(13);
        TextView rendererWarn = new TextView(this);
        rendererWarn.setText("ВАЖНО: рендерер меняй именно в настройках ВЕРСИИ NTNH Phone (не в глобальных — настройка версии перебивает глобальную), строка «OpenGL Implementation» → MobileGlues. GL4ES/Krypton не подойдут: Angelica требует OpenGL 3.3 core. Проверка: в логе запуска должно быть «Renderer: MobileGlues». VirGL в FCL не встроен — это скачиваемый плагин-рендерер. И в настройках версии впиши в «JVM аргументы» (НЕ в «Аргументы лаунчера» строкой выше!): -Dceleritas.lwjglService=org.taumc.celeritas.lwjgl.lwjgl2.LWJGL2Service — без этого Angelica уходит в StackOverflow (glFenceSync) на MobileGlues.");
        rendererWarn.setTextColor(Color.rgb(255, 190, 110));
        rendererWarn.setTextSize(14);
        root.addView(rendererWarn);
        root.addView(help);

        setContentView(root);
        log("NTNH Phone Installer \u0433\u043e\u0442\u043e\u0432. \u0412\u0441\u0442\u0440\u043e\u0435\u043d\u043d\u044b\u0435 \u0430\u0441\u0441\u0435\u0442\u044b: pack.zip "
                + humanSize(assetSize("pack.zip")) + ", fcl.apk " + humanSize(assetSize("fcl.apk")));
    }

    private Button bigButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextSize(17);
        b.setAllCaps(false);
        b.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, (int) (64 * getResources().getDisplayMetrics().density));
        lp.setMargins(0, (int) (10 * getResources().getDisplayMetrics().density), 0, 0);
        b.setLayoutParams(lp);
        return b;
    }

    private Button smallButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextSize(14);
        b.setAllCaps(false);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.setMargins(0, (int) (8 * getResources().getDisplayMetrics().density), 0, 0);
        b.setLayoutParams(lp);
        return b;
    }

    // ---------------------------------------------------------------- status
    private String installedLauncher() {
        PackageManager pm = getPackageManager();
        for (String pkg : LAUNCHER_PKGS) {
            try {
                PackageInfo pi = pm.getPackageInfo(pkg, 0);
                return pkg + " " + pi.versionName;
            } catch (PackageManager.NameNotFoundException ignored) {
            }
        }
        return null;
    }

    private void refreshStatus() {
        String l = installedLauncher();
        statusView.setText(l != null
                ? "\u041b\u0430\u0443\u043d\u0447\u0435\u0440 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d: " + l
                : "\u041b\u0430\u0443\u043d\u0447\u0435\u0440 \u0435\u0449\u0451 \u043d\u0435 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d \u2014 \u0436\u043c\u0438 \u0428\u0430\u0433 1");
        btnLauncher.setText(l != null
                ? "\u0428\u0430\u0433 1 \u2022 \u041b\u0430\u0443\u043d\u0447\u0435\u0440 \u0433\u043e\u0442\u043e\u0432 (\u043e\u0442\u043a\u0440\u044b\u0442\u044c)"
                : "\u0428\u0430\u0433 1 \u2022 \u0423\u0441\u0442\u0430\u043d\u043e\u0432\u0438\u0442\u044c \u043b\u0430\u0443\u043d\u0447\u0435\u0440 FCL");
    }

    // ---------------------------------------------------------------- step 1
    private void onLauncherClicked() {
        if (busy) return;
        if (installedLauncher() != null) {
            openLauncher();
            return;
        }
        if (assetSize("fcl.apk") <= 0) {
            log("fcl.apk \u043d\u0435 \u0432\u0441\u0442\u0440\u043e\u0435\u043d \u0432 \u044d\u0442\u043e\u0442 APK \u2014 \u043e\u0442\u043a\u0440\u044b\u0432\u0430\u044e \u0441\u043a\u0430\u0447\u0438\u0432\u0430\u043d\u0438\u0435 FCL \u0441 GitHub.");
            openUrl(FCL_RELEASES);
            return;
        }
        runBusy(() -> {
            try {
                File dir = new File(getCacheDir(), "cache");
                dir.mkdirs();
                File out = new File(dir, "fcl.apk");
                copyAsset("fcl.apk", out);
                log("FCL \u0438\u0437\u0432\u043b\u0451\u0447\u0435\u043d (" + humanSize(out.length()) + "). \u0417\u0430\u043f\u0443\u0441\u043a\u0430\u044e \u0441\u0438\u0441\u0442\u0435\u043c\u043d\u044b\u0439 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u0449\u0438\u043a\u2026");
                runOnUiThread(() -> installApk(out));
            } catch (Exception e) {
                log("ERR step1: " + e);
            }
        });
    }

    private void installApk(File apk) {
        if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
            log("\u0420\u0430\u0437\u0440\u0435\u0448\u0438 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0443 \u0438\u0437 \u043d\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u043d\u044b\u0445 \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u043e\u0432 \u0434\u043b\u044f \u044d\u0442\u043e\u0433\u043e \u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u044f \u0432\u043a\u043b\u044e\u0447\u0438\u0441\u0435\u0439\u0441\u044f \u0432 \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0430\u0445 \u0438 \u043d\u0430\u0436\u043c\u0438 \u0428\u0430\u0433 1 \u0441\u043d\u043e\u0432\u0430.");
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + getPackageName())));
            } catch (Exception ignored) {
            }
            return;
        }
        Intent i = new Intent(Intent.ACTION_VIEW);
        i.setDataAndType(fileProviderUri(apk), "application/vnd.android.package-archive");
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivity(i);
            log("\u041d\u0430\u0436\u043c\u0438 \u00ab\u0423\u0441\u0442\u0430\u043d\u043e\u0432\u0438\u0442\u044c\u00bb \u0432 \u0441\u0438\u0441\u0442\u0435\u043c\u043d\u043e\u043c \u0434\u0438\u0430\u043b\u043e\u0433\u0435.");
        } catch (Exception e) {
            log("ERR install intent: " + e + " \u2014 \u0440\u0430\u0437\u0440\u0435\u0448\u0438 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0443 \u0438\u0437 \u043d\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u043d\u044b\u0445 \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u043e\u0432 \u044d\u0442\u043e\u0433\u043e \u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u044e.");
            try {
                Intent s = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + getPackageName()));
                startActivity(s);
            } catch (Exception ignored) {
            }
        }
    }

    // ---------------------------------------------------------------- step 2
    private void onPackClicked() {
        if (busy) return;
        doPackInstall();
    }

    private void doPackInstall() {
        runBusy(() -> {
            try {
                Uri uri = extractPackToDownloads();
                log("Pack \u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u0430 \u0432 \u0417\u0430\u0433\u0440\u0443\u0437\u043a\u0438/NTNH-Phone-FCL.zip \u2014 \u043e\u0442\u043a\u0440\u044b\u0432\u0430\u044e \u0432 FCL.");
                runOnUiThread(() -> openPackWithLauncher(uri));
            } catch (Exception e) {
                log("ERR step2: " + e);
            }
        });
    }

    private Uri extractPackToDownloads() throws IOException {
        if (Build.VERSION.SDK_INT >= 29) {
            ContentResolver cr = getContentResolver();
            ContentValues v = new ContentValues();
            v.put(MediaStore.Downloads.DISPLAY_NAME, PACK_NAME);
            v.put(MediaStore.Downloads.MIME_TYPE, "application/zip");
            v.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
            v.put(MediaStore.Downloads.IS_PENDING, 1);
            Uri uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
            if (uri == null) throw new IOException("MediaStore insert failed");
            try (OutputStream os = cr.openOutputStream(uri);
                 InputStream is = getAssets().open("pack.zip")) {
                copyStream(is, os);
            }
            v.clear();
            v.put(MediaStore.Downloads.IS_PENDING, 0);
            cr.update(uri, v, null, null);
            return uri;
        }
        // API 26-28: MediaStore Downloads relative path unavailable; stage in cache
        // and hand FCL our content:// uri (file:// would throw FileUriExposedException).
        File dir = new File(getCacheDir(), "cache");
        dir.mkdirs();
        File out = new File(dir, PACK_NAME);
        try (OutputStream os = new FileOutputStream(out);
             InputStream is = getAssets().open("pack.zip")) {
            copyStream(is, os);
        }
        return fileProviderUri(out);
    }

    private void openPackWithLauncher(Uri uri) {
        if (installedLauncher() == null) {
            log("\u0412\u041d\u0418\u041c\u0410\u041d\u0418\u0415: FCL \u0435\u0449\u0451 \u043d\u0435 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d. \u0421\u0435\u0439\u0447\u0430\u0441 \u0432\u044b\u0431\u0435\u0440\u0435\u0442\u0435 FCL \u2014 \u043d\u0435\u0442 \u0442\u0430\u043a\u043e\u0433\u043e \u0432 \u0441\u043f\u0438\u0441\u043a\u0435. "
                    + "\u0421\u043d\u0430\u0447\u0430\u043b\u0430 \u0441\u0434\u0435\u043b\u0430\u0439 \u0428\u0430\u0433 1, \u043f\u043e\u0442\u043e\u043c \u0441\u043d\u043e\u0432\u0430 \u0428\u0430\u0433 2 (zip \u0443\u0436\u0435 \u0432 \u0417\u0430\u0433\u0440\u0443\u0437\u043a\u0430\u0445).");
        }
        Intent i = new Intent(Intent.ACTION_VIEW);
        i.setDataAndType(uri, "application/zip");
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivity(Intent.createChooser(i, "\u041e\u0442\u043a\u0440\u044b\u0442\u044c \u0441\u0431\u043e\u0440\u043a\u0443 \u0432 FCL"));
            log("\u0412\u044b\u0431\u0435\u0440\u0438 FCL \u2192 \u0434\u0430\u043b\u0435\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u0435 \u0438\u043c\u043f\u043e\u0440\u0442\u0430 \u043c\u043e\u0434\u043f\u0430\u043a\u0430 \u0432\u0441\u0451\u0441\u0442\u0432\u0438.");
        } catch (Exception e) {
            log("ERR: \u043d\u0435 \u0447\u0435\u043c \u043e\u0442\u043a\u0440\u044b\u0442\u044c zip: " + e);
        }
    }

    // ---------------------------------------------------------------- step 3 (SAF fallback)
    private void onManualClicked() {
        if (busy) return;
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        try {
            startActivityForResult(i, REQ_TREE);
            log("\u0412\u044b\u0431\u0435\u0440\u0438 \u043f\u0430\u043f\u043a\u0443 .minecraft \u0441\u0432\u0435\u0439 \u0432\u0435\u0440\u0441\u0438\u0438 \u0432 FCL (\u0438\u043b\u0438 \u043e\u0431\u0449\u0443\u044e .minecraft) \u0438 \u043d\u0430\u0436\u043c\u0438 \u0420\u0430\u0437\u0440\u0435\u0448\u0438\u0442\u044c.");
        } catch (Exception e) {
            log("ERR SAF: " + e);
        }
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != REQ_TREE || result != RESULT_OK || data == null || data.getData() == null) return;
        Uri tree = data.getData();
        try {
            getContentResolver().takePersistableUriPermission(tree,
                    Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
        } catch (Exception ignored) {
        }
        runBusy(() -> {
            try {
                int files = copyPackToTree(tree);
                log("\u0413\u043e\u0442\u043e\u0432\u043e: \u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043e \u0444\u0430\u0439\u043b\u043e\u0432: " + files
                        + ". \u0417\u0430\u043f\u0443\u0441\u043a\u0430\u0439 FCL \u0438 \u0438\u0433\u0440\u0440\u0430\u0439 \u0441\u043e\u0437\u0434\u0430\u043d\u043d\u0443\u044e \u0432\u0435\u0440\u0441\u0438\u044e 1.7.10.");
            } catch (Exception e) {
                log("ERR step3: " + e);
            }
        });
    }

    /** Unpack pack.zip (CurseForge layout: manifest.json + overrides/...) into the picked tree. */
    private int copyPackToTree(Uri treeUri) throws Exception {
        String rootId = DocumentsContract.getTreeDocumentId(treeUri);
        Uri rootDoc = DocumentsContract.buildDocumentUriUsingTree(treeUri, rootId);
        int count = 0;
        try (ZipInputStream zis = new ZipInputStream(getAssets().open("pack.zip"))) {
            ZipEntry e;
            byte[] buf = new byte[1 << 16];
            while ((e = zis.getNextEntry()) != null) {
                String name = e.getName().replace('\\', '/');
                if (name.equals("manifest.json") || name.endsWith("/")) continue;
                if (name.startsWith("overrides/")) name = name.substring("overrides/".length());
                if (name.contains("..")) continue;
                Uri parent = ensureDirs(treeUri, rootDoc, name.substring(0, Math.max(0, name.lastIndexOf('/'))));
                String fileName = name.substring(name.lastIndexOf('/') + 1);
                String mime = "application/octet-stream";
                int dot = fileName.lastIndexOf('.');
                if (dot > 0) {
                    String t = android.webkit.MimeTypeMap.getSingleton()
                            .getMimeTypeFromExtension(fileName.substring(dot + 1).toLowerCase());
                    if (t != null) mime = t;
                }
                deleteIfExists(treeUri, parent, fileName);
                Uri doc = DocumentsContract.createDocument(getContentResolver(), parent, mime, fileName);
                if (doc == null) throw new IOException("createDocument failed: " + name);
                try (OutputStream os = getContentResolver().openOutputStream(doc)) {
                    int n;
                    while ((n = zis.read(buf)) > 0) os.write(buf, 0, n);
                }
                count++;
                if (count % 50 == 0) log("... " + name);
            }
        }
        return count;
    }

    private Uri ensureDirs(Uri treeUri, Uri rootDoc, String relDir) throws Exception {
        if (relDir == null || relDir.isEmpty()) return rootDoc;
        Uri cur = rootDoc;
        for (String seg : relDir.split("/")) {
            if (seg.isEmpty() || seg.equals(".")) continue;
            Uri found = findChild(treeUri, cur, seg, true);
            if (found == null) {
                found = DocumentsContract.createDocument(getContentResolver(), cur,
                        DocumentsContract.Document.MIME_TYPE_DIR, seg);
                if (found == null) throw new IOException("Cannot create dir " + seg);
            }
            cur = found;
        }
        return cur;
    }

    private Uri findChild(Uri treeUri, Uri parentDoc, String name, boolean dir) throws Exception {
        String parentId = DocumentsContract.getDocumentId(parentDoc);
        Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, parentId);
        String[] proj = {DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                DocumentsContract.Document.COLUMN_MIME_TYPE};
        try (Cursor c = getContentResolver().query(children, proj, null, null, null)) {
            if (c == null) return null;
            while (c.moveToNext()) {
                String n = c.getString(1);
                String mime = c.getString(2);
                boolean isDir = DocumentsContract.Document.MIME_TYPE_DIR.equals(mime);
                if (name.equals(n) && isDir == dir) {
                    return DocumentsContract.buildDocumentUriUsingTree(treeUri, c.getString(0));
                }
            }
        }
        return null;
    }

    private void deleteIfExists(Uri treeUri, Uri parentDoc, String name) {
        try {
            Uri f = findChild(treeUri, parentDoc, name, false);
            if (f != null) DocumentsContract.deleteDocument(getContentResolver(), f);
        } catch (Exception ignored) {
        }
    }

    // ---------------------------------------------------------------- helpers
    private void openLauncher() {
        String l = installedLauncher();
        if (l == null) {
            log("\u041b\u0430\u0443\u043d\u0447\u0435\u0440 \u043d\u0435 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d \u2014 \u0441\u043d\u0430\u0447\u0430\u043b\u0430 \u0428\u0430\u0433 1.");
            return;
        }
        Intent i = getPackageManager().getLaunchIntentForPackage(l.split(" ")[0]);
        if (i != null) startActivity(i);
        else log("ERR: \u0442\u043e\u0447\u043a\u0438 \u0432\u0445\u043e\u0434\u0430 \u043d\u0435\u0442 \u0443 " + l);
    }

    private void openUrl(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Exception e) {
            log("ERR openUrl: " + e);
        }
    }

    private Uri fileProviderUri(File f) {
        // file must live under cacheDir/cache/... (see FileProvider.resolve)
        String rel = f.getAbsolutePath().substring(getCacheDir().getAbsolutePath().length() + 1);
        Uri.Builder b = new Uri.Builder()
                .scheme("content")
                .authority(getPackageName() + ".provider");
        for (String seg : rel.split("/")) b.appendPath(Uri.encode(seg));
        return b.build();
    }

    private void copyAsset(String asset, File out) throws IOException {
        try (InputStream is = getAssets().open(asset);
             OutputStream os = new FileOutputStream(out)) {
            copyStream(is, os);
        }
    }

    private void copyStream(InputStream is, OutputStream os) throws IOException {
        byte[] buf = new byte[1 << 16];
        int n;
        long total = 0;
        while ((n = is.read(buf)) > 0) {
            os.write(buf, 0, n);
            total += n;
            if (total % (32 << 20) < buf.length) {
                final long t = total;
                runOnUiThread(() -> log("... \u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043e " + humanSize(t)));
            }
        }
        os.flush();
    }

    private long assetSize(String name) {
        // Assets are inserted STORED by build.sh, so openFd gives length instantly.
        // (Never stream-count 700 MB on the UI thread.)
        try (android.content.res.AssetFileDescriptor afd = getAssets().openFd(name)) {
            return afd.getLength();
        } catch (Exception e) {
            return -1; // missing or compressed: size unknown, presence probed lazily by actions
        }
    }

    private void runBusy(Runnable r) {
        if (busy) return;
        busy = true;
        setButtonsEnabled(false);
        progress.setVisibility(ProgressBar.VISIBLE);
        new Thread(() -> {
            try {
                r.run();
            } finally {
                runOnUiThread(() -> {
                    busy = false;
                    setButtonsEnabled(true);
                    progress.setVisibility(ProgressBar.GONE);
                    refreshStatus();
                });
            }
        }).start();
    }

    private void setButtonsEnabled(boolean en) {
        btnLauncher.setEnabled(en);
        btnPack.setEnabled(en);
        btnManual.setEnabled(en);
    }

    private void log(String s) {
        runOnUiThread(() -> {
            String cur = logView.getText().toString();
            logView.setText(cur.isEmpty() ? s : cur + "\n" + s);
        });
    }

    private static String humanSize(long bytes) {
        if (bytes < 0) return "n/a";
        if (bytes < 1024) return bytes + " B";
        double v = bytes;
        String[] u = {"KB", "MB", "GB"};
        int i = -1;
        do {
            v /= 1024;
            i++;
        } while (v >= 1024 && i < u.length - 1);
        return String.format("%.1f %s", v, u[i]);
    }
}
