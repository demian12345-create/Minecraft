/* Curvy Pipes NativeLoader shim, rebuilt for Android/Bionic (aarch64).
 *
 * The jar ships NativeLoader-aarch64.so linked against glibc
 * (DT_NEEDED libc.so.6, symbols mmap@GLIBC_2.17 etc.). Android's
 * Bionic linker can never satisfy that -> dlopen fails with
 * 'library "libc.so.6" not found' (log 7fbsQAY), even from the
 * app-private tmpdir.
 *
 * This is a faithful reimplementation of that tiny shim (3.2 KB,
 * semantics reverse-engineered from the shipped aarch64 and x86-64
 * binaries, identical logic in both):
 *  - allocPagesRW(size): mmap(NULL, size, PROT_READ|PROT_WRITE,
 *        MAP_PRIVATE|MAP_ANONYMOUS, -1, 0)
 *  - wrapBuffer(addr, cap): JNIEnv vtable[229] (offset 0x728)
 *        NewDirectByteBuffer
 *  - setAndRunPagesRX(addr, len, table, entry, obj):
 *        table[0..3] = {free, malloc, realloc, posix_memalign};
 *        mprotect(addr, len, PROT_READ|PROT_EXEC);
 *        entry(env, obj, entry)   (tail jump in the original)
 *  - JNI_OnLoad: return JNI_VERSION_1_8
 *
 * Build (zig cc cross-compiles without an NDK; the musl stub libc
 * records DT_NEEDED libc.so, which is exactly what Bionic wants,
 * and musl symbols are unversioned):
 *   zig cc -target aarch64-linux-musl -O2 -fPIC -shared \
 *       -Wl,--hash-style=both -o NativeLoader-aarch64.so shim.c
 *
 * The builder (patch_curvypipes_native_loader) swaps this file into
 * the jar in place of the glibc entry whenever it sees the
 * "libc.so.6" marker.
 */
typedef long long jlong;
typedef void *jobject;
extern void *mmap(void *, unsigned long, int, int, int, long);
extern int mprotect(const void *, unsigned long, int);
extern void free(void *);
extern void *malloc(unsigned long);
extern void *realloc(void *, unsigned long);
extern int posix_memalign(void **, unsigned long, unsigned long);

struct JniTable {
    void *reserved[229]; /* NewDirectByteBuffer = vtable[229], offset 0x728 */
    jobject (*NewDirectByteBuffer)(void *env, void *addr, jlong cap);
};
typedef struct { struct JniTable *vtable; } JNIEnv;

jlong Java_cyb0124_NativeLoader_allocPagesRW(void *env, jobject thiz, jlong size) {
    (void)env; (void)thiz;
    return (jlong)mmap((void *)0, (unsigned long)size, 1 /*PROT_READ*/ | 2 /*PROT_WRITE*/,
                       2 /*MAP_PRIVATE*/ | 0x20 /*MAP_ANONYMOUS*/, -1, 0L);
}

jobject Java_cyb0124_NativeLoader_wrapBuffer(void *env, jobject thiz, jlong addr, jlong cap) {
    (void)thiz;
    JNIEnv *e = (JNIEnv *)env;
    return e->vtable->NewDirectByteBuffer(env, (void *)addr, cap);
}

typedef void (*EntryFn)(void *env, jobject obj, void *entry);
void Java_cyb0124_NativeLoader_setAndRunPagesRX(void *env, jobject thiz, jlong addr,
                                                jlong len, void *table, void *entry, jobject obj) {
    (void)thiz;
    void **t = (void **)table;
    t[0] = (void *)free;
    t[1] = (void *)malloc;
    t[2] = (void *)realloc;
    t[3] = (void *)posix_memalign;
    mprotect((const void *)addr, (unsigned long)len, 1 /*PROT_READ*/ | 4 /*PROT_EXEC*/);
    ((EntryFn)entry)(env, obj, entry);
}

int JNI_OnLoad(void *vm, void *reserved) {
    (void)vm; (void)reserved;
    return 0x00010008; /* JNI_VERSION_1_8, as in the original */
}
