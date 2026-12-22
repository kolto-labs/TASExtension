/* Control channel (contract C1, section 10): loopback TCP, NDJSON, kptas-wire/1.
 * Python listens; the shim connects from the entry detour. Requests are only
 * read on the harness fiber: before start, and at the gate. The game is never
 * blocked outside the gate.
 *
 * Verbs: hello, tier.lock, clock, subscribe, ring.attach, capture, start,
 * step, input, wait, digest, mem.read, semantic.read, gate, restore, verify,
 * stats, bye (and quit). Others: unsupported.
 *
 * Require hello, tier lock and clock before start. Full resource restore
 * remains unqualified. Raw restore and memory writes are lab only. */
#include "shim.h"

int g_wire_ok;
static SOCKET g_sock = INVALID_SOCKET;
static char *g_rbuf;
static u32 g_rn;
#define RBUF ((1u << 20) + 2u)
static char *g_out;
#define OBUF (4u << 20)
static char *g_jent;
#define JBUF (256u << 10)
static u8 *g_scratch;
#define SCRATCH (8u << 20)

static char g_tier[16] = "lab";
static int g_tier_locked;
static int g_sub_tick, g_sub_event, g_sub_watch, g_sub_log, g_sub_desync;
static i64 g_start_id = -1, g_step_id = -1, g_wait_id = -1;
static u64 g_step_left;
static char g_wait_event[32];
static u64 g_wait_deadline, g_wait_begin;
static u32 g_wait_base;
static int g_release;
static input_t g_input;          /* held input for the running request */
static char g_req_note[256] = ".";
static int g_first_tick;
static int hello_ok, clock_ok, capture_ok;
static u32 g_verbclass_tick, g_verbclass_acc;
static u64 load_ticks[1024];
static u32 g_events_step;
static u32 g_last_load_done;
static u8 g_last_jdig[32];

#define VC_INPUT 1u
#define VC_GATE 4u
#define VC_CLOCK 8u
#define VC_WAIT 16u
#define VC_CAPTURE 32u
#define VC_READ 64u

static int send_all(const char *p, u32 n) {
    while (n) {
        int s = send(g_sock, p, (int)(n > 65536 ? 65536 : n), 0);
        if (s <= 0) return 0;
        p += s;
        n -= (u32)s;
    }
    return 1;
}

void wire_send_line(buf_t *b) {
    if (g_sock == INVALID_SOCKET) return;
    b_ch(b, '\n');
    if (b->overflow || b->n > (1u << 20)) kst_fatal("wire line overflow");
    if (!send_all(b->p, b->n)) {
        slog("wire: send failed, peer gone; terminating");
        TerminateProcess(GetCurrentProcess(), 3);
    }
}

int wire_connect(void) {
    char port[16];
    if (!GetEnvironmentVariableA("KPTAS_PORT", port, sizeof port)) return 0;
    u32 p = (u32)k_parse_u64(port, 0);
    WSADATA wd;
    if (WSAStartup(MAKEWORD(2, 2), &wd) != 0) { slog("WSAStartup failed"); return 0; }
    g_rbuf = (char *)core_alloc(RBUF);
    g_out = (char *)core_alloc(OBUF);
    g_jent = (char *)core_alloc(JBUF);
    g_scratch = (u8 *)core_alloc(SCRATCH);
    if (!g_rbuf || !g_out || !g_jent || !g_scratch) { slog("core alloc failed"); return 0; }
    for (int attempt = 0; attempt < 300; attempt++) {
        SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        struct sockaddr_in a;
        memset(&a, 0, sizeof a);
        a.sin_family = AF_INET;
        a.sin_port = htons((u16)p);
        a.sin_addr.s_addr = htonl(0x7f000001u);
        if (connect(s, (struct sockaddr *)&a, sizeof a) == 0) {
            int one = 1;
            setsockopt(s, IPPROTO_TCP, TCP_NODELAY, (const char *)&one, sizeof one);
            g_sock = s;
            g_wire_ok = 1;
            slog("wire: connected to 127.0.0.1:%u", p);
            return 1;
        }
        closesocket(s);
        Sleep(100);
    }
    slog("wire: connect to port %u failed", p);
    return 0;
}

/* 1 = line ready (NUL-terminated, consumed from buffer by caller via *consumed), 0 = timeout, -1 = closed */
static int recv_line(char **line, u32 *consumed, u32 timeout_ms) {
    for (;;) {
        for (u32 i = 0; i < g_rn; i++) {
            if (g_rbuf[i] == '\n') {
                g_rbuf[i] = 0;
                *line = g_rbuf;
                *consumed = i + 1;
                return 1;
            }
        }
        if (g_rn >= RBUF - 1) return -1;
        fd_set fs;
        FD_ZERO(&fs);
        FD_SET(g_sock, &fs);
        struct timeval tv = {(long)(timeout_ms / 1000), (long)((timeout_ms % 1000) * 1000)};
        int r = select(0, &fs, NULL, NULL, &tv);
        if (r < 0) return -1;
        if (r == 0) return 0;
        int n = recv(g_sock, g_rbuf + g_rn, (int)(RBUF - 1 - g_rn), 0);
        if (n <= 0) return -1;
        g_rn += (u32)n;
    }
}

static void consume(u32 n) {
    memmove(g_rbuf, g_rbuf + n, g_rn - n);
    g_rn -= n;
}

/* ---- replies ---- */
static void reply_begin(buf_t *b, i64 id) {
    b_init(b, g_out, OBUF);
    b_str(b, "{\"id\":");
    b_i64(b, id);
    b_str(b, ",\"ok\":true,\"result\":");
}
static void reply_end(buf_t *b) {
    b_str(b, "}");
    wire_send_line(b);
}
static void reply_err(i64 id, const char *code, const char *msg) {
    buf_t b;
    b_init(&b, g_out, OBUF);
    b_str(&b, "{\"id\":");
    b_i64(&b, id);
    b_str(&b, ",\"ok\":false,\"error\":{\"code\":");
    b_jstr(&b, code);
    b_str(&b, ",\"message\":");
    b_jstr(&b, msg);
    b_str(&b, "}}");
    wire_send_line(&b);
}

static void step_report(buf_t *b, int waited) {
    b_str(b, "{\"epoch\":1,\"events\":[");
    for (u32 i = 0; i < g_events_step; i++) {
        if (i) b_ch(b, ',');
        b_str(b, "{\"name\":\"load.done\",\"tick\":");
        b_u64(b, load_ticks[i]);
        b_ch(b, '}');
    }
    b_str(b, "],\"journal\":\"");
    b_hex(b, g_last_jdig, 32);
    b_str(b, "\",\"outcome\":\"alive\",\"reason\":");
    b_u64(b, g_capture_on && g_root_valid ? 255 : 1);
    b_str(b, ",\"restore_point\":false");
    b_str(b, ",\"server_passes\":");
    b_u64(b, g_gate.server_passes);
    b_str(b, ",\"state_root\":");
    if (g_capture_on && g_root_valid) { b_ch(b, '"'); b_hex(b, g_root, 32); b_ch(b, '"'); }
    else b_str(b, "null");
    b_str(b, ",\"subticks\":");
    b_u64(b, g_gate.subticks);
    b_str(b, ",\"tick\":");
    b_u64(b, g_gate.tick);
    b_str(b, ",\"verbclass\":");
    b_u64(b, g_verbclass_acc);
    if (waited >= 0) { b_str(b, ",\"waited\":"); b_u64(b, (u64)waited); }
    b_str(b, "}");
}

/* ---- hello ---- */
static void file_sha256(const char *path, u8 out[32], int *ok) {
    HANDLE h = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
    *ok = 0;
    if (h == INVALID_HANDLE_VALUE) return;
    sha256_t s;
    sha256_init(&s);
    for (;;) {
        DWORD got = 0;
        if (!ReadFile(h, g_scratch, SCRATCH, &got, NULL) || got == 0) break;
        sha256_update(&s, g_scratch, got);
    }
    CloseHandle(h);
    sha256_final(&s, out);
    *ok = 1;
}

static void list_json(buf_t *b, const char *csv) {
    b_ch(b, '[');
    const char *p = csv;
    int first = 1;
    while (*p) {
        const char *q = p;
        while (*q && *q != ',') q++;
        if (!first) b_ch(b, ',');
        first = 0;
        b_jstrn(b, p, (u32)(q - p));
        p = *q ? q + 1 : q;
    }
    b_ch(b, ']');
}

static void modules_now(char *out, u32 cap) {
    u32 peb;
    __asm__ volatile("movl %%fs:0x30,%0" : "=r"(peb));
    u32 ldr = *(u32 *)(uintptr_t)(peb + 0x0c);
    u32 head = ldr + 0x0c, cur = *(u32 *)(uintptr_t)head;
    u32 n = 0;
    out[0] = 0;
    for (int i = 0; cur != head && i < 128; i++) {
        u16 len = *(u16 *)(uintptr_t)(cur + 0x2c);  /* BaseDllName */
        u32 bufp = *(u32 *)(uintptr_t)(cur + 0x30);
        if (n && n + 1 < cap) out[n++] = ',';
        for (u32 j = 0; bufp && j < len / 2u && n + 1 < cap; j++) out[n++] = (char)((wchar_t *)(uintptr_t)bufp)[j];
        out[n] = 0;
        cur = *(u32 *)(uintptr_t)cur;
    }
}

static void do_hello(i64 id) {
    buf_t b;
    char path[MAX_PATH];
    u8 shim_sha[32], exe_sha[32];
    int ok1 = 0, ok2 = 0;
    if (GetModuleFileNameA(g_self, path, MAX_PATH)) file_sha256(path, shim_sha, &ok1);
    if (GetModuleFileNameA(NULL, path, MAX_PATH)) file_sha256(path, exe_sha, &ok2);
    static char mods[4096];
    modules_now(mods, sizeof mods);
    reply_begin(&b, id);
    b_str(&b, "{\"build\":\"k1_gog_103\",\"caps\":{\"capture\":true,\"clock\":[\"virtual\"],\"context\":\"fiber\"");
    b_str(&b, ",\"dinput\":\"virtual_device\",\"gl_names\":\"virtual\",\"handles\":\"virtual\",\"heap\":\"arena\"");
    b_str(&b, ",\"messages\":\"interpose\",\"restore\":false,\"tick_verbclass\":true,\"poll_schema\":1,\"wire_revision\":3,\"tier_ceiling\":\"lab\",\"clock_modes\":[\"virtual\"],\"fiber\":true,\"ring\":true,\"input_paths\":[\"dinput\"],\"thread_models\":[\"slots\"],\"tick_source\":\"winmain_loop_head\",\"threads\":\"slots_serial\"}");
    b_str(&b, ",\"epoch\":1,\"exe_sha256\":\"");
    if (ok2) b_hex(&b, exe_sha, 32);
    b_str(&b, "\",\"hooks\":");
    list_json(&b, g_hooks_list);
    b_str(&b, ",\"load_order\":");
    list_json(&b, g_modlist);
    b_str(&b, ",\"modules\":");
    list_json(&b, mods);
    b_str(&b, ",\"proto\":\"" PROTO "\",\"seed_hooked\":");
    b_str(&b, (g_clk.mode == 0 && k_strstr(g_hooks_list, "exe:GetTickCount")) ? "true" : "false");
    b_str(&b, ",\"shim\":\"" SHIM_NAME " " SHIM_VERSION "\",\"shim_sha256\":\"");
    if (ok1) b_hex(&b, shim_sha, 32);
    b_str(&b, "\",\"text_sha256\":\"");
    b_hex(&b, g_text_sha, 32);
    b_str(&b, "\"}");
    reply_end(&b);
}

/* ---- input args ---- */
static void parse_input(jnode *args, input_t *in) {
    memset(in, 0, sizeof *in);
    jnode *k = jget(args, "keys");
    if (k && k->type == J_ARR)
        for (jnode *c = k->child; c; c = c->next) {
            i64 d = jint(c, 0);
            if (d > 0 && d < 256) in->keys[d >> 3] |= (u8)(1u << (d & 7));
        }
    jnode *bt = jget(args, "buttons");
    if (bt && bt->type == J_ARR)
        for (jnode *c = bt->child; c; c = c->next) {
            const char *s = jstr(c, "");
            if (k_streq(s, "lmb")) in->buttons |= 1;
            else if (k_streq(s, "rmb")) in->buttons |= 2;
            else if (k_streq(s, "mmb")) in->buttons |= 4;
        }
    jnode *m = jget(args, "mouse");
    if (m) {
        jnode *a = jget(m, "abs"), *r = jget(m, "rel");
        if (a && a->type == J_ARR && a->child && a->child->next) {
            in->has_abs = 1;
            in->abs_x = (int)jint(a->child, 0);
            in->abs_y = (int)jint(a->child->next, 0);
        }
        if (r && r->type == J_ARR && r->child && r->child->next) {
            in->rel_x = (int)jint(r->child, 0);
            in->rel_y = (int)jint(r->child->next, 0);
        }
    }
    in->wheel = (int)jint(jget(args, "wheel"), 0);
}

static void set_note(jnode *args) {
    const char *n = jstr(jget(args, "note"), ".");
    u32 l = (u32)strlen(n);
    if (l > sizeof g_req_note - 1) l = sizeof g_req_note - 1;
    memcpy(g_req_note, n, l);
    g_req_note[l] = 0;
}

/* ---- digest verb ---- */
static void do_digest(i64 id, jnode *args) {
    buf_t b;
    reply_begin(&b, id);
    b_ch(&b, '{');
    jnode *regs = jget(args, "regions");
    int first = 1;
    if (regs && regs->type == J_ARR) {
        for (jnode *c = regs->child; c; c = c->next) {
            const char *r = jstr(c, "");
            if (!first) b_ch(&b, ',');
            first = 0;
            b_jstr(&b, r);
            b_ch(&b, ':');
            if (k_streq(r, "data.pages")) {
                static u8 pages[256 * 16];
                u32 np = 0;
                journal_data_pages(pages, &np);
                b_ch(&b, '[');
                for (u32 i = 0; i < np; i++) {
                    if (i) b_ch(&b, ',');
                    b_ch(&b, '"');
                    b_hex(&b, pages + i * 16, 16);
                    b_ch(&b, '"');
                }
                b_ch(&b, ']');
            } else {
                /* "0xADDR:LEN" */
                const char *e;
                u64 a = k_parse_u64(r, &e);
                u64 l = (*e == ':') ? k_parse_u64(e + 1, 0) : 0;
                u8 d[16];
                if (a && l && l < (1u << 30) && !IsBadReadPtr((void *)(uintptr_t)a, (UINT_PTR)l)) {
                    blake2s128((const void *)(uintptr_t)a, (u32)l, d);
                    b_ch(&b, '"'); b_hex(&b, d, 16); b_ch(&b, '"');
                } else b_str(&b, "null");
            }
        }
    }
    b_ch(&b, '}');
    reply_end(&b);
    g_verbclass_tick |= VC_CAPTURE;
}

static void do_memread(i64 id, jnode *args) {
    u64 a = (u64)jint(jget(args, "addr"), 0);
    u64 l = (u64)jint(jget(args, "len"), 0);
    if (!a || !l || l > 65536) { reply_err(id, "bad_args", "addr and 0 < len <= 65536"); return; }
    if (IsBadReadPtr((void *)(uintptr_t)a, (UINT_PTR)l)) { reply_err(id, "bad_args", "unreadable range"); return; }
    buf_t b;
    reply_begin(&b, id);
    b_str(&b, "{\"data_b64\":\"");
    b_b64(&b, (const u8 *)(uintptr_t)a, (u32)l);
    b_str(&b, "\"}");
    reply_end(&b);
    g_verbclass_tick |= VC_READ;
}

static int b64v(char c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '+') return 62;
    if (c == '/') return 63;
    return -1;
}

/* mem.write (lab only, see verb_allowed): raw bytes at addr. */
static void do_memwrite(i64 id, jnode *args) {
    static u8 data[65536];
    u64 a = (u64)jint(jget(args, "addr"), 0);
    const char *s = jstr(jget(args, "data_b64"), "");
    u32 n = 0, acc = 0, bits = 0;
    for (; *s && *s != '='; s++) {
        int v = b64v(*s);
        if (v < 0) { reply_err(id, "bad_args", "data_b64"); return; }
        acc = (acc << 6) | (u32)v;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            if (n >= sizeof data) { reply_err(id, "bad_args", "more than 65536 bytes"); return; }
            data[n++] = (u8)(acc >> bits);
        }
    }
    if (!a || !n) { reply_err(id, "bad_args", "addr and data_b64"); return; }
    if (IsBadWritePtr((void *)(uintptr_t)a, n)) { reply_err(id, "bad_args", "unwritable range"); return; }
    memcpy((void *)(uintptr_t)a, data, n);
    g_verbclass_tick |= (1u << 16);
    slog("mem.write %x+%u (lab)", (u32)a, n);
    buf_t b;
    reply_begin(&b, id);
    b_str(&b, "{\"written\":");
    b_u64(&b, n);
    b_ch(&b, '}');
    reply_end(&b);
}

static int event_fired(void) {
    if (k_streq(g_wait_event, "load.done")) return g_load_done_count != g_wait_base;
    if (k_streq(g_wait_event, "tick")) return 0;
    return 0;
}

/* Read-only, gate-sampled watches. Never retain a pointer into the JSON pool. */
typedef struct {
    char id[65];
    u32 address, size;
    u8 comparison[64], prior[64];
    int test, matched;
} gate_watch;
static gate_watch watches[32];

static int hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c-'0';
    if (c >= 'a' && c <= 'f') return c-'a'+10;
    if (c >= 'A' && c <= 'F') return c-'A'+10;
    return -1;
}

static void configure_watch(i64 rid, jnode *args, int remove) {
    const char *id = jstr(jget(args,"id"),"");
    if (!*id || strlen(id)>64) { reply_err(rid,"bad_args","watch id"); return; }
    gate_watch *slot = NULL;
    for (int i=0; i<32; i++) {
        if (k_streq(watches[i].id,id)) { slot=&watches[i]; break; }
        if (!slot && !watches[i].id[0]) slot=&watches[i];
    }
    if (!slot) { reply_err(rid,"bad_args","watch capacity"); return; }
    gate_watch w = {0};
    if (!remove) {
        i64 address=jint(jget(args,"addr"),0), size=jint(jget(args,"len"),0);
        if (size<1 || size>64 || address<65536 || address>0x7fffffff-size ||
            IsBadReadPtr((const void *)(uintptr_t)address,(u32)size)) {
            reply_err(rid,"bad_args","unreadable watch range"); return;
        }
        w.address=(u32)address; w.size=(u32)size;
        memcpy(w.id,id,strlen(id)+1);
        const char *cond=jstr(jget(args,"cond"),"");
        if (!k_streq(cond,"change")) {
            if (strlen(cond)!=3+2*w.size || (memcmp(cond,"eq:",3) && memcmp(cond,"ne:",3))) {
                reply_err(rid,"bad_args","watch condition"); return;
            }
            w.test=cond[0]=='e' ? 1 : 2;
            for (u32 i=0;i<w.size;i++) {
                int hi=hex_nibble(cond[3+2*i]),lo=hex_nibble(cond[4+2*i]);
                if (hi<0 || lo<0) { reply_err(rid,"bad_args","watch hex"); return; }
                w.comparison[i]=(u8)((hi<<4)|lo);
            }
        }
        memcpy(w.prior,(const void *)(uintptr_t)w.address,w.size);
    }
    *slot=w;
    if (!remove) g_sub_watch=1;
    g_verbclass_tick |= VC_READ;
    buf_t b;
    reply_begin(&b,rid); b_str(&b,"{}"); reply_end(&b);
}

static int sample_watches(void) {
    int stop = 0;
    for (u32 i=0;i<32;i++) {
        gate_watch *w=&watches[i];
        if (!w->id[0]) continue;
        g_verbclass_tick |= VC_READ;
        const void *p=(const void *)(uintptr_t)w->address;
        if (IsBadReadPtr(p,w->size)) kst_fatal("watch mapping lost");
        int diff=memcmp(p,w->comparison,w->size)!=0;
        int match=w->test==1 ? !diff : diff;
        int hit=w->test ? (match && !w->matched) : (memcmp(p,w->prior,w->size)!=0);
        w->matched=match;
        memcpy(w->prior,p,w->size);
        if (!hit) continue;
        stop=g_sub_watch;
        if (g_sub_watch && g_wire_ok) {
            buf_t b;
            b_init(&b,g_out,OBUF);
            b_str(&b,"{\"push\":\"watch.hit\",\"id\":"); b_jstr(&b,w->id);
            b_str(&b,",\"tick\":"); b_u64(&b,g_gate.tick);
            b_str(&b,",\"value\":\""); b_hex(&b,w->prior,w->size); b_str(&b,"\"}");
            wire_send_line(&b);
        }
    }
    return stop;
}

/* ---- dispatch ---- */
static int verb_allowed(const char *v) {
    /* writes outside the game's own recorded states need an explicit lab lock;
     * an unlocked session behaves like tas */
    if (k_streq(v, "mem.write") || k_streq(v, "semantic.apply"))
        return g_tier_locked && k_streq(g_tier, "lab");
    return 1;
}

static void handle(char *line, u32 len, int phase) {
    jnode *req = json_parse(line, len);
    if (!req) { reply_err(-1, "bad_args", "unparseable request"); return; }
    i64 id = jint(jget(req, "id"), -1);
    const char *verb = jstr(jget(req, "verb"), "");
    jnode *args = jget(req, "args");
    buf_t b;
    if (!verb_allowed(verb)) { reply_err(id, "refused", "verb outside the locked tier"); return; }

    if (k_streq(verb, "hello")) {
        if (!k_streq(jstr(jget(args, "proto"), ""), PROTO)) { reply_err(id,"bad_args","protocol"); return; }
        if (hello_ok) { reply_err(id,"state","duplicate hello"); return; }
        if (jint(jget(args,"wire_revision"),0) != 3) {
            reply_err(id,"unsupported","wire revision 3 required"); return;
        }
        hello_ok = 1;
        do_hello(id); return;
    }
    if (!k_streq(verb,"bye") && (!hello_ok || (!g_tier_locked && !k_streq(verb,"tier.lock")))) {
        reply_err(id,"state","hello and tier.lock required"); return;
    }
    if (k_streq(verb, "tier.lock")) {
        const char *t = jstr(jget(args, "tier"), "lab");
        if (g_gate.started) { reply_err(id, "state", "tier.lock must come before start"); return; }
        if (!k_streq(t, "lab") && !k_streq(t, "tas")) { reply_err(id, "bad_args", "tier must be lab or tas"); return; }
        if (g_tier_locked && !k_streq(t, g_tier)) { reply_err(id, "refused", "tier already locked"); return; }
        memcpy(g_tier, t, strlen(t) + 1);
        g_tier_locked = 1;
        reply_begin(&b, id);
        b_str(&b, "{\"allow\":[\"hello\",\"tier.lock\",\"clock\",\"subscribe\",\"ring.attach\",\"capture\",\"start\",\"step\",\"input\",\"wait\",\"digest\",\"mem.read\",\"semantic.read\",\"watch\",\"watch.rm\",\"gate\",\"verify\",\"stats\",\"bye\"");
        if (k_streq(t, "lab")) b_str(&b, ",\"mem.write\",\"restore\"");
        b_str(&b, "],\"tier\":");
        b_jstr(&b, g_tier);
        b_ch(&b, '}');
        reply_end(&b);
        return;
    }
    if (k_streq(verb, "clock")) {
        const char *mode = jstr(jget(args, "mode"), "virtual");
        if (!k_streq(mode, "virtual") && g_tier_locked && k_streq(g_tier, "tas")) { reply_err(id, "refused", "tas requires the virtual clock"); return; }
        if (!k_streq(mode, g_clk.mode ? "wall" : "virtual")) { reply_err(id, "state", "mode differs from the DllMain origin"); return; }
        i64 q = jint(jget(args, "qpf_hz"), (i64)g_clk.qpf);
        i64 u0 = jint(jget(args, "uptime0_ms"), (i64)g_clk.uptime0_ms);
        i64 ft = jint(jget(args, "initial_realtime"), jint(jget(args, "initial_ft"), (i64)g_clk.initial_ft));
        if ((u64)q != g_clk.qpf || (u64)u0 != g_clk.uptime0_ms || (u64)ft != g_clk.initial_ft) {
            reply_err(id, "state", "clock origin must repeat the one DllMain installed (KPTAS_CLOCK)");
            return;
        }
        i64 hz = jint(jget(args, "hz"), g_clk.hz);
        if (hz < 1 || hz > 1000) { reply_err(id, "bad_args", "hz out of range"); return; }
        if ((u32)hz != g_clk.hz) {
            if (!g_gate.started) g_clk.hz = (u32)hz;
            else {
                /* new segment from the next tick */
                u64 n1 = g_gate.tick + 1;
                u64 v1 = g_clk.seg_v + (n1 - g_clk.seg_tick) * 1000000ull / g_clk.hz;
                g_clk.seg_tick = n1;
                g_clk.seg_v = v1;
                g_clk.hz = (u32)hz;
            }
        }
        reply_begin(&b, id);
        g_verbclass_tick |= VC_CLOCK;
        clock_ok = 1;
        b_str(&b, "{\"hooked\":");
        list_json(&b, g_hooks_list);
        b_str(&b, ",\"mode\":");
        b_jstr(&b, g_clk.mode ? "wall" : "virtual");
        b_str(&b, ",\"us_per_tick\":");
        b_u64(&b, 1000000ull / g_clk.hz);
        b_ch(&b, '}');
        reply_end(&b);
        return;
    }
    if (k_streq(verb,"watch") || k_streq(verb,"watch.rm")) {
        if (phase!=1) { reply_err(id,"state","watch needs a held gate"); return; }
        configure_watch(id,args,k_streq(verb,"watch.rm")); return;
    }
    if (k_streq(verb, "subscribe")) {
        jnode *t = jget(args, "topics");
        if (!t || t->type!=J_ARR) { reply_err(id,"bad_args","topics array required"); return; }
        int ticks=0, events=0, watch=0, logs=0, desync=0;
        for (jnode *c=t->child; c; c=c->next) {
            const char *topic=jstr(c,"");
            if (k_streq(topic,"tick") || k_streq(topic,"journal")) ticks=1;
            else if (k_streq(topic,"event")) events=1;
            else if (k_streq(topic,"watch.hit")) watch=1;
            else if (k_streq(topic,"log")) logs=1;
            else if (k_streq(topic,"desync")) desync=1;
            else { reply_err(id,"unsupported","unknown topic"); return; }
        }
        g_sub_tick=ticks; g_sub_event=events; g_sub_watch=watch;
        g_sub_log=logs; g_sub_desync=desync;
        reply_begin(&b, id);
        b_str(&b, "{}");
        reply_end(&b);
        return;
    }
    if (k_streq(verb, "start")) {
        if (phase != 0 || g_gate.started) { reply_err(id, "state", "already started"); return; }
        if (!clock_ok) { reply_err(id,"state","clock required"); return; }
        if ((!capture_ok || !kst_ring_attached())) {
            reply_err(id,"state","ring and capture negotiation required"); return;
        }
        g_gate.started = 1;
        g_gate.tick = 0;
        clock_set_tick(0);
        clock_tick_reset();
        journal_tick_reset();
        msg_tick_reset();
        g_client_count = g_server_count = g_us_count = 0;
        g_start_id = id;
        g_verbclass_tick |= VC_GATE | VC_CLOCK;
        if (g_capture_on) g_verbclass_tick |= VC_CAPTURE;
        g_verbclass_acc = 0;
        g_release = 1;
        return;
    }
    if (k_streq(verb, "step") || k_streq(verb, "wait")) {
        if (phase != 1) { reply_err(id, "state", "step and wait run at the gate after start"); return; }
        if (k_streq(verb, "wait")) {
            if (!k_streq(jstr(jget(args, "event"), ""), "load.done")) {
                reply_err(id, "unsupported", "only load.done is observable"); return;
            }
            i64 timeout = jint(jget(args, "timeout"), 1800);
            if (timeout < 1 || timeout > 0x7fffffff) {
                reply_err(id, "bad_args", "invalid wait timeout"); return;
            }
        }
        parse_input(args, &g_input);
        set_note(args);
        g_first_tick = jget(args, "first") ? (jget(args, "first")->type == J_BOOL ? (int)jget(args, "first")->num : 1) : 1;
        g_events_step = 0;
        g_verbclass_acc = 0;
        if (k_streq(verb, "step")) {
            i64 n = jint(jget(args, "n"), 1);
            if (n < 0) { reply_err(id, "bad_args", "n < 0"); return; }
            if (n == 0) {
                reply_begin(&b, id);
                step_report(&b, -1);
                reply_end(&b);
                return;
            }
            g_step_left = (u64)n;
            g_step_id = id;
        } else {
            const char *ev = jstr(jget(args, "event"), "");
            u32 l = (u32)strlen(ev);
            if (l >= sizeof g_wait_event) l = sizeof g_wait_event - 1;
            memcpy(g_wait_event, ev, l);
            g_wait_event[l] = 0;
            g_wait_begin = g_gate.tick;
            g_wait_deadline = g_gate.tick + (u64)jint(jget(args, "timeout"), 1800);
            g_wait_base = g_load_done_count;
            g_wait_id = id;
        }
        g_release = 1;
        return;
    }
    if (k_streq(verb, "input")) {
        g_verbclass_tick |= VC_INPUT;
        parse_input(args, &g_input);
        set_note(args);
        reply_begin(&b, id);
        b_str(&b, "{\"for_tick\":");
        b_u64(&b, g_gate.tick + 1);
        b_ch(&b, '}');
        reply_end(&b);
        return;
    }
    if (k_streq(verb, "ring.attach")) {
        if (g_gate.started || ((!clock_ok || kst_ring_attached()))) {
            reply_err(id,"state","ring attachment out of order"); return;
        }
        const char *path = jstr(jget(args, "path"), "");
        i64 mb = jint(jget(args, "mb"), 0);
        static WCHAR wpath[520];
        if (!*path || MultiByteToWideChar(CP_ACP, 0, path, -1, wpath, 520) <= 0) { reply_err(id, "bad_args", "path"); return; }
        if (!kst_ring_attach(wpath, (u32)mb)) { reply_err(id, "internal", "ring attach failed"); return; }
        reply_begin(&b, id);
        b_str(&b, "{\"capacity\":");
        b_u64(&b, K->ring_cap);
        b_str(&b, ",\"write_pos\":");
        b_u64(&b, K->ring_wpos);
        b_ch(&b, '}');
        reply_end(&b);
        return;
    }
    if (k_streq(verb, "capture")) {
        if (g_gate.started) { reply_err(id, "state", "capture must be set before start"); return; }
        if ((!clock_ok || !kst_ring_attached())) {
            reply_err(id,"state","ring required before capture"); return;
        }
        capture_ok = 1;
        jnode *en = jget(args, "enabled");
        g_sweep_every = (u32)jint(jget(args, "keyframe_every"), 600);
        g_capture_on = en ? (int)en->num : 1;
        reply_begin(&b, id);
        b_str(&b, "{\"classes\":[{\"name\":\"game_arena\",\"ranges\":[[\"0x31000000\",\"0x71000000\"]]},");
        b_str(&b, "{\"name\":\"image_data\",\"ranges\":[[\"0x0078d000\",\"0x00836000\"]]},");
        b_str(&b, "{\"name\":\"harness_game\",\"ranges\":[[\"0x0e000000\",\"0x0e400000\"]]}],\"enabled\":");
        b_str(&b, g_capture_on ? "true" : "false");
        b_str(&b, ",\"ring\":");
        b_str(&b, kst_ring_attached() ? "true" : "false");
        b_ch(&b, '}');
        reply_end(&b);
        return;
    }
    if (k_streq(verb, "restore")) {
        if (!k_streq(g_tier,"lab")) { reply_err(id,"refused","resource restore unqualified"); return; }
        if (phase != 1) { reply_err(id, "state", "restore runs at the gate after start"); return; }
        if (!g_capture_on) { reply_err(id, "state", "capture is off"); return; }
        i64 t = jint(jget(args, "tick"), -1);
        const char *rh = jstr(jget(args, "root"), "");
        const char *path = jstr(jget(args, "path"), "");
        u8 root[32];
        if (t < 0 || strlen(rh) != 64 || !*path) { reply_err(id, "bad_args", "tick, root (64 hex) and path"); return; }
        for (int i = 0; i < 32; i++) {
            u32 v = 0;
            for (int j = 0; j < 2; j++) {
                char c = rh[i * 2 + j];
                if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'))) {
                    reply_err(id, "bad_args", "invalid restore root"); return;
                }
                v = (v << 4) | (u32)(c >= 'a' ? c - 'a' + 10 : c >= 'A' ? c - 'A' + 10 : c - '0');
            }
            root[i] = (u8)v;
        }
        buf_t rb;
        static char rbuf[4096];
        b_init(&rb, rbuf, sizeof rbuf);
        int ok = state_restore((u64)t, root, path, &rb);
        b_term(&rb);
        reply_begin(&b, id);
        b_raw(&b, rb.p, rb.n);
        reply_end(&b);
        if (ok) {
            g_last_load_done = g_load_done_count;
            g_events_step = 0;
            g_verbclass_tick |= (1u << 9);
        }
        return;
    }
    if (k_streq(verb, "verify") || k_streq(verb, "stats")) {
        const char *expected = NULL;
        if (k_streq(verb,"verify")) {
            if (!g_capture_on || !g_root_valid || phase != 1) {
                reply_err(id,"state","no captured state"); return;
            }
            if (!k_streq(jstr(jget(args,"level"),"full_root"),"full_root")) {
                reply_err(id,"unsupported","only full_root is available"); return;
            }
            expected = jstr(jget(args,"expect_root"),NULL);
            if (expected && strlen(expected) != 64) {
                reply_err(id,"bad_args","expected 32-byte root"); return;
            }
            g_verbclass_tick |= VC_CAPTURE;
        }
        reply_begin(&b, id);
        state_audit_json(&b, expected);
        reply_end(&b);
        if (expected && g_sub_desync) {
            char hex[65];
            b_init(&b,hex,sizeof hex); b_hex(&b,g_root,32); b_term(&b);
            if (!k_streq(expected,hex)) {
                b_init(&b,g_out,OBUF);
                b_str(&b,"{\"push\":\"desync\",\"tick\":"); b_u64(&b,g_gate.tick);
                b_str(&b,",\"root\":"); b_jstr(&b,hex); b_ch(&b,'}'); wire_send_line(&b);
            }
        }
        return;
    }
    if (k_streq(verb, "digest")) { do_digest(id, args); return; }
    if (k_streq(verb, "mem.read")) { do_memread(id, args); return; }
    if (k_streq(verb, "mem.write")) { do_memwrite(id, args); return; }
    if (k_streq(verb, "semantic.read")) {
        buf_t j;
        u8 d[32];
        b_init(&j, g_jent, JBUF);
        journal_tick(&j, d);
        b_term(&j);
        reply_begin(&b, id);
        b_str(&b, "{\"values\":");
        b_raw(&b, j.p, j.n);
        b_ch(&b, '}');
        reply_end(&b);
        g_verbclass_tick |= VC_READ;
        return;
    }
    if (k_streq(verb, "gate")) {
        if (jget(args,"on") && !jget(args,"on")->num) {
            reply_err(id,"unsupported","gate release requires step"); return;
        }
        reply_begin(&b, id);
        g_verbclass_tick |= VC_GATE;
        b_str(&b, "{\"held\":");
        b_str(&b, phase == 1 ? "true" : "false");
        b_str(&b, ",\"tick\":");
        b_u64(&b, g_gate.tick);
        b_ch(&b, '}');
        reply_end(&b);
        return;
    }
    if (k_streq(verb, "bye") || k_streq(verb, "quit")) {
        i64 code = jint(jget(args, "exit"), 0);
        reply_begin(&b, id);
        b_str(&b, "{}");
        reply_end(&b);
        slog("bye: terminating with %d at tick %u", (int)code, (u32)g_gate.tick);
        shutdown(g_sock, SD_SEND);
        TerminateProcess(GetCurrentProcess(), (UINT)code);
        return;
    }
    if (g_sub_log) {
        b_init(&b,g_out,OBUF);
        b_str(&b,"{\"push\":\"log\",\"message\":\"unsupported verb\",\"tick\":");
        b_u64(&b,g_gate.tick); b_ch(&b,'}'); wire_send_line(&b);
    }
    reply_err(id, "unsupported", "verb not implemented on the native shim");
}

int wire_service(int phase) {
    if (phase == 0 && !g_wire_ok) {
        if (!wire_connect()) {
            slog("wire: no channel; running free (gate releases immediately)");
            return 1;
        }
    }
    for (;;) {
        char *line;
        u32 used;
        int r = recv_line(&line, &used, 10);
        if (r < 0) {
            slog("wire: peer closed; terminating");
            TerminateProcess(GetCurrentProcess(), 2);
            return 1;
        }
        if (r == 0) {
            if (phase == 1) msg_gate_pump();
            continue;
        }
        handle(line, used - 1, phase);
        consume(used);
        if (g_release) {
            g_release = 0;
            return 1;
        }
    }
}

/* Called at each gate on the harness fiber: close tick n, answer, serve, stage tick n+1. */
static LARGE_INTEGER g_qpf_real, g_t_release;

void wire_gate_hook(void) {
    buf_t j;
    LARGE_INTEGER t0, t1;
    if (!g_qpf_real.QuadPart) QueryPerformanceFrequency(&g_qpf_real);
    QueryPerformanceCounter(&t0);
    u32 run_us = g_t_release.QuadPart ? (u32)((t0.QuadPart - g_t_release.QuadPart) * 1000000 / g_qpf_real.QuadPart) : 0;
    b_init(&j, g_jent, JBUF);
    journal_tick(&j, g_last_jdig);
    if (j.overflow) kst_fatal("journal overflow");
    QueryPerformanceCounter(&t1);
    u32 jr_us = (u32)((t1.QuadPart - t0.QuadPart) * 1000000 / g_qpf_real.QuadPart);
    b_term(&j);
    state_capture(g_gate.tick, j.p, j.n);
    int watched = sample_watches();
    g_verbclass_acc |= g_verbclass_tick;
    while (g_load_done_count != g_last_load_done) {
        if (g_events_step >= 1024) kst_fatal("too many load events in one step");
        load_ticks[g_events_step++] = g_gate.tick;
        if (g_sub_event) {
            buf_t b;
            b_init(&b,g_out,OBUF);
            b_str(&b,"{\"push\":\"event\",\"name\":\"load.done\",\"tick\":");
            b_u64(&b,g_gate.tick); b_ch(&b,'}'); wire_send_line(&b);
        }
        g_last_load_done++;
    }

    if (g_wire_ok && g_sub_tick) {
        buf_t b;
        b_init(&b, g_out, OBUF);
        b_str(&b, "{\"push\":\"tick\",\"tick\":");
        b_u64(&b, g_gate.tick);
        b_str(&b, ",\"ext\":");
        b_u64(&b, g_msg_ext_n);
        /* Keep controller actions outside the simulation digest. Both
         * drivers save this exact per-commit mask in their side logs. */
        b_str(&b, ",\"verbclass\":");
        b_u64(&b, g_verbclass_tick);
        b_str(&b, ",\"run_us\":");
        b_u64(&b, run_us);
        b_str(&b, ",\"journal_us\":");
        b_u64(&b, jr_us);
        if (g_guard_first_site) {
            b_str(&b, ",\"trip_site\":\"");
            b_hexu32(&b, g_guard_first_site);
            b_ch(&b, '"');
        }
        if (g_capture_on && g_root_valid) {
            b_str(&b, ",\"root\":\"");
            b_hex(&b, g_root, 32);
            b_str(&b, "\",\"cap\":");
            state_stats_json(&b);
        }
        b_str(&b, ",\"entry\":");
        b_raw(&b, j.p, j.n);
        b_ch(&b, '}');
        wire_send_line(&b);
    }
    int hold = 1;
    if (g_start_id >= 0) {
        buf_t b;
        reply_begin(&b, g_start_id);
        step_report(&b, -1);
        reply_end(&b);
        g_start_id = -1;
    } else if (g_step_id >= 0) {
        if (--g_step_left == 0 || watched) {
            buf_t b;
            reply_begin(&b, g_step_id);
            step_report(&b, -1);
            reply_end(&b);
            g_step_id = -1;
        } else hold = 0;
    } else if (g_wait_id >= 0) {
        int fired = event_fired();
        if (fired || watched || g_gate.tick >= g_wait_deadline) {
            buf_t b;
            reply_begin(&b, g_wait_id);
            step_report(&b, (int)(g_gate.tick - g_wait_begin));
            reply_end(&b);
            g_wait_id = -1;
        } else hold = 0;
    }
    g_verbclass_tick = 0;
    if (!g_wire_ok) hold = 0;
    if (hold) wire_service(1);

    /* stage tick n+1 */
    u32 ms = (u32)((g_clk.uptime0_ms * 1000ull + g_clk.seg_v + (g_gate.tick + 1 - g_clk.seg_tick) * 1000000ull / g_clk.hz) / 1000ull);
    di_stage(&g_input, g_first_tick, ms, g_input_hash);
    g_first_tick = 0;
    memcpy(g_note, g_req_note, sizeof g_note);
    g_verbclass_tick |= VC_GATE | VC_INPUT;
    if (!g_clk.mode) g_verbclass_tick |= VC_CLOCK;
    if (g_wait_id >= 0) g_verbclass_tick |= VC_WAIT;
    if (g_capture_on) g_verbclass_tick |= VC_CAPTURE;
    QueryPerformanceCounter(&g_t_release);
}
