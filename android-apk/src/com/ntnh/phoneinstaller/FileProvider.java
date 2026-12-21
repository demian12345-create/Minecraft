package com.ntnh.phoneinstaller;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.UriMatcher;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * Minimal framework-only ContentProvider that serves files from cacheDir.
 * Used to hand the bundled FCL .apk to the system installer without
 * androidx FileProvider. URI form: content://<authority>/cache/<path...>
 */
public class FileProvider extends ContentProvider {
    private static final int CACHE = 1;
    private final UriMatcher matcher = new UriMatcher(UriMatcher.NO_MATCH);

    @Override
    public boolean onCreate() {
        matcher.addURI(getAuthority(), "cache/*", CACHE);
        // "cache/*" with trailing wildcard also matches deeper paths in UriMatcher.
        return true;
    }

    private String getAuthority() {
        return getContext().getPackageName() + ".provider";
    }

    private File resolve(Uri uri) throws FileNotFoundException {
        if (matcher.match(uri) != CACHE) throw new FileNotFoundException("Unknown uri: " + uri);
        StringBuilder rel = new StringBuilder();
        // pathSegments[0] == "cache"
        for (int i = 1; i < uri.getPathSegments().size(); i++) {
            if (rel.length() > 0) rel.append(File.separator);
            rel.append(uri.getPathSegments().get(i));
        }
        File base;
        try {
            base = new File(getContext().getCacheDir(), "cache").getCanonicalFile();
            File f = new File(base, rel.toString()).getCanonicalFile();
            if (!f.getPath().startsWith(base.getPath())) throw new FileNotFoundException("Escapes cache");
            return f;
        } catch (java.io.IOException e) {
            throw new FileNotFoundException(e.getMessage());
        }
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        File f = resolve(uri);
        if (!f.isFile()) throw new FileNotFoundException("No file: " + f);
        int m = ParcelFileDescriptor.MODE_READ_ONLY;
        if ("w".equals(mode) || "wt".equals(mode)) m = ParcelFileDescriptor.MODE_WRITE_ONLY
                | ParcelFileDescriptor.MODE_CREATE;
        return ParcelFileDescriptor.open(f, m);
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection,
                        String[] selectionArgs, String sortOrder) {
        MatrixCursor c = new MatrixCursor(new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE});
        try {
            File f = resolve(uri);
            c.addRow(new Object[]{f.getName(), f.length()});
        } catch (FileNotFoundException ignored) {
        }
        return c;
    }

    @Override
    public String getType(Uri uri) {
        String ext = MimeTypeMap.getFileExtensionFromUrl(uri.toString());
        String t = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
        return t != null ? t : "application/octet-stream";
    }

    @Override public Uri insert(Uri uri, ContentValues values) { throw new UnsupportedOperationException(); }
    @Override public int delete(Uri uri, String selection, String[] selectionArgs) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) { throw new UnsupportedOperationException(); }
}
