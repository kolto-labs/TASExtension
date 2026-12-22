/* K1 GOG movie telemetry. Keep Wine's devices and libTAS's clocks.
 * All counters rewind with the guest. No wire, scheduler or KST state. */
#include "shim.h"

int g_movie_trace;
typedef struct {
    u32 magic, failed, gates, draws, seeds, last_seed, rng_order, count;
    u32 counters[5];
    u32 devices;
    struct poll_record {
        u32 serial, gate, update, device, method, hr, flags, count;
        u8 digest[16];
    } polls[1024];
    u32 clock_mask,clock_order,worker_reads;
    struct clock_read { u32 count,lo,hi; } clocks[5];
} movie_t;
static movie_t *trace;

_Static_assert(offsetof(movie_t,clock_mask) == 49208,"movie telemetry layout");

static BOOL (WINAPI *real_qpc)(LARGE_INTEGER *);
static BOOL (WINAPI *real_qpf)(LARGE_INTEGER *);
static DWORD (WINAPI *real_ticks)(void);
static void (WINAPI *real_filetime)(FILETIME *);
static DWORD (WINAPI *real_millis)(void);

static void observe_time(u32 slot,u32 lo,u32 hi) {
    if (cur_rtid() != g_main_rtid) {
        InterlockedIncrement((volatile LONG *)&trace->worker_reads);
        return;
    }
    struct clock_read *r = &trace->clocks[slot];
    r->lo = lo;
    r->hi = hi;
    r->count++;
    u32 h = (trace->clock_order ^ slot)*16777619u;
    trace->clock_order = ((h ^ lo)*16777619u ^ hi)*16777619u;
}

static BOOL WINAPI counter(LARGE_INTEGER *v) {
    BOOL ok = real_qpc(v);
    if (ok) observe_time(0,v->LowPart,(u32)v->HighPart);
    return ok;
}
static BOOL WINAPI frequency(LARGE_INTEGER *v) {
    BOOL ok = real_qpf(v);
    if (ok) observe_time(1,v->LowPart,(u32)v->HighPart);
    return ok;
}
static DWORD WINAPI ticks(void) {
    DWORD t = real_ticks();
    observe_time(2,t,0);
    return t;
}
static void WINAPI wall(FILETIME *v) {
    real_filetime(v);
    observe_time(3,v->dwLowDateTime,v->dwHighDateTime);
}
static DWORD WINAPI millis(void) {
    DWORD t = real_millis();
    observe_time(4,t,0);
    return t;
}

int movie_begin(void) {
    trace = VirtualAlloc((void *)0x69000000u, sizeof *trace, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (!trace || !core_init(1u<<20)) return 0;
    g_movie_trace = 1;
    g_present_every = 1;
    trace->counters[0] = (u32)(uintptr_t)&g_client_count;
    trace->counters[1] = (u32)(uintptr_t)&g_server_count;
    trace->counters[2] = (u32)(uintptr_t)&g_us_count;
    trace->counters[3] = (u32)(uintptr_t)&g_us_depth;
    trace->counters[4] = (u32)(uintptr_t)&g_load_done_count;
    gate_install();
    /* PeekMessage, client, server, screen, module completion, rand, srand. */
    if (g_hooks_n != 7) return 0;
    HMODULE exe = GetModuleHandleA(NULL);
    real_qpc = iat_hook(exe,"kernel32.dll","QueryPerformanceCounter",(void *)counter);
    real_qpf = iat_hook(exe,"kernel32.dll","QueryPerformanceFrequency",(void *)frequency);
    real_ticks = iat_hook(exe,"kernel32.dll","GetTickCount",(void *)ticks);
    real_filetime = iat_hook(exe,"kernel32.dll","GetSystemTimeAsFileTime",(void *)wall);
    real_millis = iat_hook(exe,"winmm.dll","timeGetTime",(void *)millis);
    trace->clock_mask = !!real_qpc | (!!real_qpf << 1) | (!!real_ticks << 2) |
                        (!!real_filetime << 3) | (!!real_millis << 4);
    trace->magic = 0x4b314d32;
    return 1;
}

void movie_gate(void) { trace->gates++; }
void movie_rng(u32 site, u32 value, int seed) {
    if (cur_rtid() != g_main_rtid) { trace->failed |= 1; return; }
    if (seed) { trace->last_seed = value; trace->seeds++; }
    else trace->draws++;
    trace->rng_order = ((trace->rng_order ^ site) * 16777619u ^ value) * 16777619u;
}

/* Clone only the returned K1 interface's table. Forward calls with the real
 * COM object as self. No mutation of a shared Wine vtable or returned data. */
typedef struct {
    void **original;
    u32 device;
    void *methods[32];
} table_t;

static table_t *table(void *self) {
    return (table_t *)((u8 *)*(void ***)self - offsetof(table_t,methods));
}

static void note(u32 device,u32 method,HRESULT hr,u32 flags,u32 count,const void *data,u32 bytes) {
    if (cur_rtid() != g_main_rtid) { trace->failed |= 2; return; }
    struct poll_record *p = &trace->polls[trace->count % 1024];
    p->gate = trace->gates;
    p->update = g_us_count;
    p->device = device;
    p->method = method;
    p->hr = (u32)hr;
    p->flags = flags;
    p->count = count;
    blake2s128(bytes ? data : "", bytes, p->digest);
    p->serial = ++trace->count;
}

static HRESULT WINAPI state_read(void *self,DWORD size,void *out) {
    table_t *t = table(self);
    HRESULT (WINAPI *fn)(void *,DWORD,void *) = t->original[9];
    HRESULT hr = fn(self,size,out);
    if (size > 256) trace->failed |= 4;
    note(t->device,9,hr,0,size,out,SUCCEEDED(hr) && out && size <= 256 ? size : 0);
    return hr;
}

static HRESULT WINAPI data_read(void *self,DWORD size,void *out,DWORD *amount,DWORD flags) {
    table_t *t = table(self);
    HRESULT (WINAPI *fn)(void *,DWORD,void *,DWORD *,DWORD) = t->original[10];
    DWORD cap = amount ? *amount : 0;
    HRESULT hr = fn(self,size,out,amount,flags);
    DWORD n = SUCCEEDED(hr) && amount ? *amount : 0;
    DWORD bytes = 0;
    if (out && n) {
        if (size != 20 || n > cap || n > 256) trace->failed |= 8;
        else bytes = size*n;
    }
    note(t->device,10,hr,flags,n,out,bytes);
    return hr;
}

static HRESULT WINAPI create_device(void *self,REFGUID id,void **out,void *outer) {
    table_t *t = table(self);
    HRESULT (WINAPI *fn)(void *,REFGUID,void **,void *) = t->original[3];
    HRESULT hr = fn(self,id,out,outer);
    if (SUCCEEDED(hr) && out && *out && id) {
        if (id->Data1 == 0x6f1d2b61u) movie_device(*out,1);
        else if (id->Data1 == 0x6f1d2b60u) movie_device(*out,2);
    }
    return hr;
}

void movie_device(void *self,u32 kind) {
    void **v = *(void ***)self;
    if (kind ? v[9] == (void *)state_read : v[3] == (void *)create_device) return;
    table_t *t = core_alloc(sizeof *t);
    if (!t) { trace->failed |= 16; return; }
    t->original = v;
    t->device = kind;
    memcpy(t->methods,v,(kind ? 32 : 11)*sizeof(void *));
    if (kind) {
        t->methods[9] = (void *)state_read;
        t->methods[10] = (void *)data_read;
        trace->devices |= kind;
    } else t->methods[3] = (void *)create_device;
    *(void ***)self = t->methods;
}
