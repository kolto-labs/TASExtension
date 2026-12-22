/* K1 movie join mode. Only the executable's imports use this dispatcher.
 * The Wine threads keep their own stacks, TLS, mutex ownership and exit codes.
 * An unhooked call from this DLL always reaches Wine. No OS thread is forcibly
 * suspended. Game code runs on only one participant until its next safe yield. */
#include "shim.h"

#define LIMIT 32
#define EXIT_UNSAFE 0x4b505407
enum phase { MOV_EMPTY, MOV_READY, MOV_RUNNING, MOV_SUSPENDED_SLOT, MOV_WAITING, MOV_SLEEPING };
typedef struct {
    HANDLE thread, run, parked;
    DWORD tid, depth, suspend, serial;
    LPTHREAD_START_ROUTINE fn;
    LPVOID arg;
    volatile LONG phase;
} worker;
static worker workers[LIMIT];
static u32 *audit; /* mode, created, joins, parks, exits, schedule, active, error */
static u32 main_depth;
static u32 *states;

/* No host pointers or handles enter the comparison. Record CRT state
 * only from its owning thread before releasing the execution grant. */
static void parked_state(worker *w,LONG phase,DWORD start,DWORD timeout,DWORD objects) {
    u32 *row = states + 8*(w-workers);
    row[0]=w->serial;
    row[1]=phase;
    row[2]=w->suspend;
    row[3]=start;
    row[4]=timeout;
    row[5]=objects;
    row[6]=row[7]=0;
    if (w->tid != cur_rtid()) return;
    u32 idx=*(const u32 *)(uintptr_t)ADDR_TLS_INDEX;
    u32 *ptd=idx<1088 ? TlsGetValue(idx) : NULL;
    if (ptd && !IsBadReadPtr(ptd,24)) {
        row[6]=1;
        row[7]=ptd[5];
    }
}
static int pumping;

static void unsafe(u32 reason) {
    audit[7] = reason;
    slog("movie scheduler stopped: reason=%u active=%u",reason,audit[6]);
    TerminateProcess(GetCurrentProcess(),EXIT_UNSAFE);
    for (;;) Sleep(INFINITE);
}

static worker *slot(DWORD id) {
    if (id == g_main_rtid) return NULL;
    for (unsigned i=0;i<LIMIT;i++)
        if (workers[i].phase && workers[i].tid == id) return &workers[i];
    return NULL;
}

static void stamp(worker *w, u32 reason) {
    audit[5] = ((audit[5] ^ w->serial)*16777619u ^ reason)*16777619u;
}

static void yield_to_main(worker *w,LONG phase,DWORD start,DWORD timeout,DWORD objects) {
    DWORD saved=GetLastError();
    parked_state(w,phase,start,timeout,objects);
    if (w->depth) unsafe(1);
    stamp(w,phase);
    ++audit[3];
    InterlockedExchange(&w->phase,phase);
    if (!SetEvent(w->parked) || WaitForSingleObject(w->run,INFINITE)!=WAIT_OBJECT_0) unsafe(2);
    if (w->phase!=MOV_RUNNING || audit[6]!=w->serial) unsafe(3);
    SetLastError(saved);
}

static DWORD WINAPI enter_worker(void *arg) {
    worker *w = arg;
    if (WaitForSingleObject(w->run,INFINITE)!=WAIT_OBJECT_0) unsafe(4);
    DWORD result=w->fn(w->arg);
    parked_state(w,MOV_EMPTY,0,0,0);
    return result;
}

/* A pass probes each waiter at most once. Probes execute on the worker
 * itself, so auto-reset events and mutexes are consumed by the correct TID.
 * An explicit wake while a worker runs requests another ordered pass. */
static volatile LONG wake_again;
static int deferred;
void movie_workers_pump(void) {
    if (!audit || main_depth || cur_rtid()!=g_main_rtid || pumping) return;
    DWORD saved = GetLastError();
    pumping = 1;
    u32 budget = 4096;
    do {
        wake_again = 0;
        for (unsigned i=0;i<LIMIT;i++) {
            worker *w = &workers[i];
            if (!w->phase || w->suspend) continue;
            if (!budget--) unsafe(5);
            audit[6] = w->serial;
            stamp(w,0x100u+w->phase);
            InterlockedExchange(&w->phase,MOV_RUNNING);
            if (!SetEvent(w->run)) unsafe(6);
            HANDLE done[2] = {w->thread,w->parked};
            DWORD ret = WaitForMultipleObjects(2,done,FALSE,120000);
            if (ret == WAIT_OBJECT_0) {
                if (w->depth) unsafe(7);
                DWORD code;
                if (!GetExitCodeThread(w->thread,&code)) unsafe(18);
                stamp(w,0x200);
                stamp(w,code);
                u32 *row=states+8*i;
                if (row[1]==MOV_EMPTY && row[6]) stamp(w,row[7]);
                memset(row,0,8*sizeof(u32));
                ++audit[4];
                CloseHandle(w->run);
                CloseHandle(w->parked);
                CloseHandle(w->thread);
                memset(w,0,sizeof *w);
                wake_again = 1;
            } else if (ret!=WAIT_OBJECT_0+1 || w->phase==MOV_RUNNING) unsafe(8);
            ++audit[2];
            audit[6] = 0;
        }
    } while (wake_again);
    pumping = 0;
    SetLastError(saved);
}

static void wake(void) {
    if (cur_rtid()==g_main_rtid) {
        if (main_depth) deferred=1;
        else movie_workers_pump();
    }
    else if (slot(cur_rtid())) wake_again = 1;
}

static HANDLE WINAPI create(LPSECURITY_ATTRIBUTES sa,SIZE_T size,LPTHREAD_START_ROUTINE fn,
                            LPVOID arg,DWORD flags,LPDWORD tid) {
    if (cur_rtid()!=g_main_rtid && !slot(cur_rtid())) unsafe(9);
    worker *w = NULL;
    for (unsigned i=0;i<LIMIT;i++) if (!workers[i].phase) { w=&workers[i]; break; }
    if (!w) unsafe(10);
    w->run = CreateEventA(NULL,FALSE,FALSE,NULL);
    w->parked = CreateEventA(NULL,FALSE,FALSE,NULL);
    if (!w->run || !w->parked) unsafe(11);
    w->fn=fn;
    w->arg=arg;
    w->suspend = !!(flags & CREATE_SUSPENDED);
    w->phase = w->suspend ? MOV_SUSPENDED_SLOT : MOV_READY;
    HANDLE h = CreateThread(sa,size,enter_worker,w,flags|CREATE_SUSPENDED,&w->tid);
    if (!h) {
        DWORD err=GetLastError();
        CloseHandle(w->run); CloseHandle(w->parked);
        memset(w,0,sizeof *w);
        SetLastError(err);
        return NULL;
    }
    HANDLE proc=GetCurrentProcess();
    if (!DuplicateHandle(proc,h,proc,&w->thread,0,FALSE,DUPLICATE_SAME_ACCESS)) unsafe(12);
    w->serial = ++audit[1];
    parked_state(w,w->phase,0,0,0);
    if (tid) *tid=w->tid;
    if (ResumeThread(h)==(DWORD)-1) unsafe(13);
    if (!w->suspend) wake();
    return h;
}

static DWORD WINAPI resume(HANDLE h) {
    worker *w=slot(GetThreadId(h));
    if (!w) return ResumeThread(h);
    DWORD old=w->suspend;
    if (old) {
        states[8*(w-workers)+2]=--w->suspend;
        if (!w->suspend) wake();
    }
    return old;
}

static DWORD WINAPI suspend(HANDLE h) {
    worker *w=slot(GetThreadId(h));
    if (!w || w->suspend>=127) unsafe(14);
    DWORD old=w->suspend++;
    states[8*(w-workers)+2]=w->suspend;
    if (w->tid==cur_rtid()) yield_to_main(w,MOV_SUSPENDED_SLOT,0,INFINITE,0);
    return old;
}

static BOOL WINAPI signal_event(HANDLE h) {
    BOOL result=SetEvent(h);
    if (result) wake();
    return result;
}

static DWORD WINAPI wait_many_ex(DWORD count,const HANDLE *handles,BOOL all,DWORD ms,BOOL alertable) {
    worker *w=slot(cur_rtid());
    DWORD start=GetTickCount();
    for (;;) {
        DWORD r=WaitForMultipleObjectsEx(count,handles,all,0,alertable);
        if (r!=WAIT_TIMEOUT || !ms) return r;
        if (!w && cur_rtid()!=g_main_rtid) return WaitForMultipleObjectsEx(count,handles,all,ms,alertable);
        if (ms!=INFINITE && GetTickCount()-start>=ms) return WAIT_TIMEOUT;
        if (w) yield_to_main(w,MOV_WAITING,start,ms,count | (!!all<<8) | (!!alertable<<9));
        else {
            if (main_depth) unsafe(15);
            movie_workers_pump();
            r=WaitForMultipleObjectsEx(count,handles,all,0,alertable);
            if (r!=WAIT_TIMEOUT) return r;
            Sleep(1);
        }
    }
}

static DWORD WINAPI wait_many(DWORD count,const HANDLE *handles,BOOL all,DWORD ms) {
    return wait_many_ex(count,handles,all,ms,FALSE);
}
static DWORD WINAPI wait_one_ex(HANDLE h,DWORD ms,BOOL alertable) {
    return wait_many_ex(1,&h,FALSE,ms,alertable);
}
static DWORD WINAPI wait_one(HANDLE h,DWORD ms) {
    return wait_one_ex(h,ms,FALSE);
}

static BOOL WINAPI release_sem(HANDLE h,LONG count,LPLONG prior) {
    BOOL ok=ReleaseSemaphore(h,count,prior);
    if (ok) wake();
    return ok;
}
static BOOL WINAPI release_mutex(HANDLE h) {
    BOOL ok=ReleaseMutex(h);
    if (ok) wake();
    return ok;
}

static void WINAPI sleep_for(DWORD ms) {
    worker *w=slot(cur_rtid());
    if (!w) { movie_workers_pump(); Sleep(ms); return; }
    DWORD start=GetTickCount();
    do { yield_to_main(w,MOV_SLEEPING,start,ms,0); } while (ms==INFINITE || GetTickCount()-start<ms);
}

static void entered(void) {
    worker *w=slot(cur_rtid());
    if (w) ++w->depth;
    else if (cur_rtid()==g_main_rtid) ++main_depth;
}
static void WINAPI enter_cs(LPCRITICAL_SECTION cs) { EnterCriticalSection(cs); entered(); }
static BOOL WINAPI try_cs(LPCRITICAL_SECTION cs) {
    if (!TryEnterCriticalSection(cs)) return FALSE;
    entered();
    return TRUE;
}
static void WINAPI leave_cs(LPCRITICAL_SECTION cs) {
    worker *w=slot(cur_rtid());
    LeaveCriticalSection(cs);
    if (w) {
        if (!w->depth) unsafe(16);
        --w->depth;
    } else if (cur_rtid()==g_main_rtid) {
        if (!main_depth) unsafe(17);
        if (!--main_depth && deferred) {
            deferred=0;
            movie_workers_pump();
        }
    }
}

int movie_workers_install(HMODULE exe,u32 *record,u32 *state) {
    states=state;
    audit=record;
#define BIND(name,fn) iat_hook(exe,"kernel32.dll",name,(void *)(fn))
    if (!BIND("CreateThread",create) || !BIND("ResumeThread",resume) ||
        !BIND("SuspendThread",suspend) || !BIND("EnterCriticalSection",enter_cs) ||
        !BIND("LeaveCriticalSection",leave_cs) || !BIND("WaitForSingleObject",wait_one)) return 0;
    BIND("TryEnterCriticalSection",try_cs);
    BIND("SetEvent",signal_event);
    BIND("ReleaseSemaphore",release_sem);
    BIND("ReleaseMutex",release_mutex);
    BIND("WaitForSingleObjectEx",wait_one_ex);
    BIND("WaitForMultipleObjects",wait_many);
    BIND("WaitForMultipleObjectsEx",wait_many_ex);
    BIND("Sleep",sleep_for);
#undef BIND
    audit[0]=1;
    return 1;
}
