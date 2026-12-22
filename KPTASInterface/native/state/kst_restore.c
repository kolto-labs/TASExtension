/* Restore to tick T at a gate: apply a record set (section 9 PAGE records, the
 * format Python writes for restore sets W) with per-page commit reconciliation,
 * skip pages already equal to the live map, verify, and emit the restore batch.
 * Registers come back through the context records in harness_game: the gate's
 * switch-back loads slot 0's record after these writes. */
#include "kst_int.h"

typedef struct __attribute__((packed)) rec_hdr {
    char magic[2];
    u8 kind, mclass;
    u16 flags, prot;
    u32 vaddr, dlen;
    u64 tick;
    u8 hash[16];
} rec_hdr;

static int writable(u16 prot) {
    if (prot & PAGE_GUARD) return 0;
    switch (prot & 0xFF) {
    case PAGE_READWRITE: case PAGE_WRITECOPY: case PAGE_EXECUTE_READWRITE: case PAGE_EXECUTE_WRITECOPY:
        return 1;
    }
    return 0;
}

static inline void mark(u32 vpn) {
    u32 i = vpn - K->vpn_lo, w = i >> 5;
    K->mark[w] |= 1u << (i & 31);
    if (w < K->mark_lo) K->mark_lo = w;
    if (w > K->mark_hi) K->mark_hi = w;
}

static const char *apply_one(const rec_hdr *h, const u8 *data, kst_restore_stats *st) {
    u32 form = h->flags & (KST_F_DATA | KST_F_ZERO | KST_F_DECOMMIT);
    u32 vpn = h->vaddr >> 12, va = h->vaddr;
    if (h->vaddr & (KST_PAGE - 1)) return "unaligned vaddr";
    if (vpn < K->vpn_lo || vpn >= K->vpn_hi) return "vaddr outside the sim set";
    pent *e = kst__pent(vpn);
    if (!e->mclass || e->mclass != h->mclass) return "memory class does not match the region";
    if (form != KST_F_DATA && form != KST_F_ZERO && form != KST_F_DECOMMIT) return "PAGE needs one form";
    if (form == KST_F_DATA && h->dlen != KST_PAGE) return "DATA page without 4096 bytes";
    st->records++;
    if (form == KST_F_DECOMMIT) {
        if (!e->present) { st->skipped++; return 0; }
        if (e->mclass == KST_IMAGE_DATA) return "image_data pages cannot be decommitted";
        if (!VirtualFree((void *)va, KST_PAGE, MEM_DECOMMIT)) return "VirtualFree(MEM_DECOMMIT) failed";
        st->decommitted++;
        e->present = 0;
        e->prot = 0;
        memset(e->key, 0, 16);
        kst__leaf_touch(vpn);
        mark(vpn);
        return 0;
    }
    const u8 *key = form == KST_F_ZERO ? KST_ZERO_KEY : h->hash;
    if (e->present && e->prot == h->prot && !memcmp(e->key, key, 16)) { st->skipped++; return 0; }
    u16 cur = e->prot;
    if (!e->present) {
        if (VirtualAlloc((void *)va, KST_PAGE, MEM_COMMIT, PAGE_READWRITE) != (void *)va) return "MEM_COMMIT failed";
        st->committed++;
        cur = PAGE_READWRITE;
    }
    DWORD old;
    if (!writable(cur)) {
        if (!VirtualProtect((void *)va, KST_PAGE, PAGE_READWRITE, &old)) return "VirtualProtect(RW) failed";
        cur = PAGE_READWRITE;
    }
    if (form == KST_F_DATA) memcpy((void *)va, data, KST_PAGE);
    else memset((void *)va, 0, KST_PAGE);
    st->written++;
    if (h->prot != cur) {
        if (!VirtualProtect((void *)va, KST_PAGE, h->prot, &old)) return "VirtualProtect(T) failed";
        st->prot_changes++;
    }
    e->present = 1;
    e->prot = h->prot;
    memcpy(e->key, key, 16);
    kst__leaf_touch(vpn);
    mark(vpn);
    return 0;
}

/* Validate the entire write set before the first mutation, including records
 * which would otherwise be skipped because the old map already has that key. */
static const char *admit_page(const rec_hdr *h, const u8 *bytes, u64 target, u32 *previous) {
    u32 vpn = h->vaddr >> 12;
    if (h->kind != KST_REC_PAGE || h->tick != target) return "wrong restore record identity";
    if ((h->vaddr & (KST_PAGE - 1)) || vpn < K->vpn_lo || vpn >= K->vpn_hi ||
        h->vaddr <= *previous) return "restore pages must be aligned, in range, sorted and unique";
    *previous = h->vaddr;
    pent *e = kst__pent(vpn);
    if (!h->mclass || e->mclass != h->mclass) return "invalid restore class";
    u8 key[16] = {0};
    if (h->flags == KST_F_DECOMMIT) {
        if (h->prot || h->dlen || h->mclass == KST_IMAGE_DATA) return "invalid decommit";
    } else {
        if (!kst__readable(h->prot)) return "unreadable restore protection";
        if (h->flags == KST_F_ZERO && !h->dlen) memcpy(key, KST_ZERO_KEY, 16);
        else if (h->flags == KST_F_DATA && h->dlen == KST_PAGE) kst_page_key(bytes, key);
        else return "invalid restore payload";
    }
    return memcmp(key,h->hash,16) ? "restore page identity mismatch" : 0;
}

/* Apply the records in buf; returns the bytes consumed (whole records only). */
static u32 apply_buf(const u8 *buf, u32 len, kst_restore_stats *st, int final, int write_pages, u32 *previous) {
    u32 off = 0;
    const char *err = 0;
    while (off < len && !err) {
        if (len - off < 40) { if (final) err = "truncated record header"; break; }
        const rec_hdr *h = (const rec_hdr *)(buf + off);
        if (h->magic[0] != 'S' || h->magic[1] != 'R') { err = "bad record magic"; break; }
        if (h->dlen > KST_PAGE) { err = "oversized restore data"; break; }
        u32 size = 40 + ((h->dlen + 7) & ~7u);
        if (size > len - off) { if (final) err = "truncated record data"; break; }
        err = admit_page(h, buf + off + 40, st->target, previous);
        if (!err && write_pages) err = apply_one(h, buf + off + 40, st);
        off += size;
    }
    if (err) kst_fatal(err);   /* memory is partly written: never continue */
    return off;
}

static int restore_finish(u64 target, const u8 expect_root[32], kst_restore_stats *st, u64 t0);

int kst_restore_records(const u8 *buf, u32 len, u64 target, const u8 expect_root[32], kst_restore_stats *st) {
    memset(st, 0, sizeof *st);
    st->target = target;
    if (!K->in_gate) kst_fatal("restore outside the gate");
    u64 t0 = kst_qpc();
    u32 previous = 0;
    apply_buf(buf, len, st, 1, 0, &previous);
    previous = 0;
    apply_buf(buf, len, st, 1, 1, &previous);
    return restore_finish(target, expect_root, st, t0);
}

/* Streaming variant: the set is read through a fixed 1 MiB buffer, so a large
 * write set never needs one contiguous allocation in the 2 GB address space. */
int kst_restore_file(const WCHAR *path, u64 target, const u8 expect_root[32], kst_restore_stats *st) {
    memset(st, 0, sizeof *st);
    st->target = target;
    if (!K->in_gate) kst_fatal("restore outside the gate");
    u64 t0 = kst_qpc();
    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, 0, OPEN_EXISTING,
                           FILE_ATTRIBUTE_NORMAL, 0);
    if (h == INVALID_HANDLE_VALUE) return -1;
    const u32 CAP = 1u << 20;
    static u8 *buf;
    if (!buf) buf = (u8 *)kst_core_alloc(CAP);
    for (int write_pages = 0; write_pages <= 1; write_pages++) {
        u32 have = 0, previous = 0;
        if (write_pages && SetFilePointer(h, 0, NULL, FILE_BEGIN) != 0)
            kst_fatal("cannot rewind restore file");
        for (;;) {
            DWORD got = 0;
            if (!ReadFile(h, buf + have, CAP - have, &got, 0)) { CloseHandle(h); kst_fatal("restore set read failed"); }
            have += got;
            int final = got == 0;
            u32 used = apply_buf(buf, have, st, final, write_pages, &previous);
            memmove(buf, buf + used, have - used);
            have -= used;
            if (final) break;
        }
    }
    CloseHandle(h);
    return restore_finish(target, expect_root, st, t0);
}

static int restore_finish(u64 target, const u8 expect_root[32], kst_restore_stats *st, u64 t0) {
    /* image shadows follow the written bytes */
    for (u32 i = 0; i < K->nreg; i++) {
        region *r = &K->reg[i];
        if (!r->ww) memcpy(r->shadow, (void *)r->base, r->size);
    }
    kst__ww_reset_all();
    u64 t1 = kst_qpc();
    /* writes landed: re-hash every changed page; then emit the restore batch */
    if (K->mark_lo != KST_NONE) {
        for (u32 w = K->mark_lo; w <= K->mark_hi; w++) {
            u32 bits = K->mark[w];
            K->mark[w] = 0;
            while (bits) {
                u32 b = (u32)__builtin_ctz(bits);
                bits &= bits - 1;
                u32 vpn = K->vpn_lo + w * 32 + b, va = vpn << 12;
                pent *e = kst__pent(vpn);
                if (!e->present) {
                    kst__emit_page(target, va, e->mclass, 0, KST_F_DECOMMIT, e->key, 0, 1);
                    continue;
                }
                u8 key[16];
                kst_page_key((void *)va, key);
                if (memcmp(key, e->key, 16)) st->verify_bad++;
                int zero = !memcmp(e->key, KST_ZERO_KEY, 16);
                kst__emit_page(target, va, e->mclass, e->prot, zero ? KST_F_ZERO : KST_F_DATA, e->key,
                               zero ? 0 : (void *)va, 1);
            }
        }
        K->mark_lo = KST_NONE;
        K->mark_hi = 0;
    }
    kst__compute_root();
    st->root_ok = expect_root ? !memcmp(K->root, expect_root, 32) : 1;
    int audited = kst_audit(&st->audit);
    if (!audited || !st->root_ok || st->verify_bad)
        kst_fatal("restore audit failed before batch commit");
    kst__emit_close(target, KST_F_RESTORE);
    u64 t2 = kst_qpc();
    st->us_apply = kst_us(t1 - t0);
    st->us_verify = kst_us(t2 - t1);
    return st->root_ok && !st->verify_bad && !(st->audit.extra | st->audit.missing | st->audit.key_mismatch |
                                               st->audit.prot_mismatch);
}


