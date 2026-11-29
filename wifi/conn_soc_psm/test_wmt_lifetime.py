#!/usr/bin/env python3
"""Compile the actual WMT queue/PSM ownership functions against deterministic mocks."""
from pathlib import Path
import subprocess
import tempfile


def function(source, signature):
    start = source.index(signature + "\n{")
    brace = source.index("{", start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


def run(root):
    source = (Path(root) / "conn_soc/core/wmt_lib.c").read_text()
    functions = "\n".join(function(source, signature) for signature in (
        "static void wmt_lib_op_signal(P_OSAL_OP pOp, INT32 result, bool cancelled)",
        "static void wmt_lib_op_put(P_OSAL_OP pOp)",
        "static void wmt_lib_op_worker_done(P_OSAL_OP pOp)",
        "static INT32 wmt_lib_ps_enable_locked(VOID)",
        "static INT32 wmt_lib_ps_disable_locked(VOID)",
        "INT32 mtk_wcn_wmt_psm_hold(VOID)",
        "INT32 DISABLE_PSM_MONITOR(void)",
        "INT32 wmt_lib_set_current_op(P_DEV_WMT pWmtDev, P_OSAL_OP pOp)",
        "P_OSAL_OP wmt_lib_get_current_op(P_DEV_WMT pWmtDev)",
        "MTK_WCN_BOOL wmt_lib_put_act_op(P_OSAL_OP pOp)",
    ))
    fixture = r'''
#define _GNU_SOURCE
#include <pthread.h>
#include <time.h>
#include <errno.h>
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#define CFG_WMT_PS_SUPPORT 1
#define VOID void
#define INT32 int
#define MTK_WCN_BOOL int
#define MTK_WCN_BOOL_FALSE 0
#define MTK_WCN_BOOL_TRUE 1
#define WMT_OPID_HW_RST 8
#define WMT_OPID_SW_RST 9
#define WMT_OPID_GPIO_STATE 10
#define WMT_OPID_PWR_SV 3
#define WMT_OPID_FUNC_ON 6
#define WMT_OPID_FUNC_OFF 7
#define WMT_ERR_FUNC(...) ((void)0)
#define pr_debug(...) ((void)0)
#define pr_info_ratelimited(...) ((void)0)
#define WARN_ON(x) (x)
#define READ_ONCE(x) (x)
static pthread_mutex_t *lock_guard(pthread_mutex_t *p) { pthread_mutex_lock(p); return p; }
static void unlock_guard(pthread_mutex_t **p) { pthread_mutex_unlock(*p); }
#define guard(x) __attribute__((cleanup(unlock_guard))) pthread_mutex_t *guard_dummy = lock_guard
#define mutex_lock(x) pthread_mutex_lock(x)
#define mutex_unlock(x) pthread_mutex_unlock(x)
typedef int atomic_t;
static int atomic_dec_and_test(atomic_t *v) { return --*v == 0; }
static int atomic_inc_return(atomic_t *v) { return ++*v; }
static void atomic_inc(atomic_t *v) { ++*v; }
static int atomic_read(atomic_t *v) { return *v; }
typedef struct { unsigned timeoutValue; } Signal;
typedef struct { struct { unsigned opId; } op; Signal signal; int result;
                 atomic_t wmt_refs; bool wmt_psm_guard, wmt_cancelled; } Op, *P_OSAL_OP;
static struct { int rFreeOpQ, rActiveOpQ, rWmtdWq; Op *pCurOP; } gDevWmt;
typedef __typeof__(&gDevWmt) P_DEV_WMT;
static pthread_mutex_t gPsPolicyLock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t gCurrentOpLock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t psm_lock = PTHREAD_MUTEX_INITIALIZER;
#define spin_lock_irqsave(lock, flags) do { (flags) = 0; pthread_mutex_lock(lock); } while (0)
#define spin_unlock_irqrestore(lock, flags) do { (void)(flags); pthread_mutex_unlock(lock); } while (0)
static int wmt_lib_psm_lock_aquire(void) { return pthread_mutex_lock(&psm_lock); }
static void wmt_lib_psm_lock_release(void) { pthread_mutex_unlock(&psm_lock); }
static int wmt_lib_ps_disable_locked(void);
static void osal_op_raise_signal(Op *op, int result) { op->result = result; }
static int gPsResumeWork, gPsHold, gPsIdleTime = 30, gPsEnable = 1;
static bool gPsOpBusy, gPsStopping, psm_log;
static unsigned gPsPendingOps;
static int freed, enqueued, fail_queue, core_dump, wake_error, enables, disables;
static int resume_work, wait_mode;
static Op *queued;
static int wmt_lib_put_op(int *queue, Op *op) {
 if (queue == &gDevWmt.rFreeOpQ) { assert(op->wmt_refs == 0); ++freed; return 1; }
 if (fail_queue) return 0;
 queued = op; ++enqueued; return 1;
}
static int mtk_wcn_stp_coredump_start_get(void) { return core_dump; }
static void osal_signal_init(Signal *s) { (void)s; }
static void osal_trigger_event(int *e) { (void)e; }
static void schedule_work(int *w) { (void)w; ++resume_work; }
static void mtk_wcn_stp_psm_enable(int idle) { assert(idle == 30); ++enables; }
static int mtk_wcn_stp_psm_disable(void) { ++disables; return wake_error; }
static void wmt_lib_op_worker_done(Op *op);
static long osal_wait_for_signal_timeout(Signal *s) {
 (void)s;
 if (wait_mode == 1) { queued->result = 0; wmt_lib_op_worker_done(queued); return 1; }
 if (wait_mode == 2) { queued->result = -1; return 1; } /* reset early signal */
 return wait_mode; /* zero timeout, negative interrupt */
}
'''
    main = r'''
static Op op(void) { Op o = {0}; o.op.opId = WMT_OPID_FUNC_ON;
 o.signal.timeoutValue = 4000; o.wmt_refs = 1; return o; }
static void reset(void) {
 assert(!gPsPendingOps); freed = enqueued = fail_queue = core_dump = enables = 0;
 resume_work = disables = wake_error = wait_mode = 0; gPsOpBusy = true;
 gPsHold = 0; gPsEnable = 1;
}
static void *power_save_thread(void *arg) {
 Op *o = arg; assert(wmt_lib_put_act_op(o)); wmt_lib_op_worker_done(o); return NULL;
}
int main(void) {
 reset(); Op a = op(); wait_mode = 1;
 assert(wmt_lib_put_act_op(&a)); assert(freed == 1 && !gPsPendingOps);
 for (int kind = 0; kind < 3; ++kind) {
  reset(); a = op(); wait_mode = kind == 0 ? 0 : kind == 1 ? -1 : 2;
  assert(!wmt_lib_put_act_op(&a)); assert(!freed && a.wmt_refs == 1);
  assert(gPsPendingOps == 1); gPsOpBusy = false;
  wmt_lib_ps_enable_locked(); assert(!enables);
  /* A policy change / last Wi-Fi hold drop cannot re-enable mid-command. */
  gPsHold = 1; wmt_lib_ps_enable_locked(); gPsHold = 0;
  assert(!enables); wmt_lib_op_worker_done(&a);
  assert(freed == 1 && !gPsPendingOps && resume_work == 1);
  wmt_lib_ps_enable_locked(); assert(enables == 1);
 }
 reset(); a = op(); fail_queue = 1;
 assert(!wmt_lib_put_act_op(&a)); assert(freed == 1 && !gPsPendingOps);
 reset(); a = op(); core_dump = 1;
 assert(!wmt_lib_put_act_op(&a)); assert(freed == 1 && !enqueued);
 reset(); a = op(); gPsOpBusy = false;
 assert(!wmt_lib_put_act_op(&a)); assert(freed == 1 && !enqueued);
 reset(); a = op(); a.signal.timeoutValue = 0;
 assert(wmt_lib_put_act_op(&a)); assert(!freed && gPsPendingOps == 1);
 wmt_lib_op_worker_done(&a); assert(freed == 1 && !gPsPendingOps);
 reset(); a = op(); a.op.opId = WMT_OPID_FUNC_OFF;
 assert(!wmt_lib_put_act_op(&a)); gPsOpBusy = false;
 /* Reset draining a queued operation uses the same worker-owned release. */
 wmt_lib_op_worker_done(&a); assert(freed == 1 && !gPsPendingOps);
 reset(); gPsEnable = 0; gPsOpBusy = false;
 assert(wmt_lib_ps_disable_locked() == 0 && disables == 1);
 wake_error = -1; assert(mtk_wcn_wmt_psm_hold() == -1 && gPsHold == 1);
 gPsHold = 0; wake_error = 0; assert(!mtk_wcn_wmt_psm_hold() && gPsHold == 1);
 reset(); a = op(); a.op.opId = WMT_OPID_PWR_SV; a.signal.timeoutValue = 0;
 pthread_t t; struct timespec deadline;
 pthread_mutex_lock(&gPsPolicyLock);
 assert(!pthread_create(&t, NULL, power_save_thread, &a));
 assert(!clock_gettime(CLOCK_REALTIME, &deadline)); deadline.tv_sec += 2;
 /* A caller's synchronous wake holds policy lock; PWR_SV must still run. */
 assert(!pthread_timedjoin_np(t, NULL, &deadline));
 pthread_mutex_unlock(&gPsPolicyLock); assert(freed == 1);
 reset(); a = op(); a.wmt_refs = 2;
 assert(!wmt_lib_set_current_op(&gDevWmt, &a));
 Op *pin = wmt_lib_get_current_op(&gDevWmt); assert(pin == &a && a.wmt_refs == 3);
 wmt_lib_op_signal(pin, -1, true); wmt_lib_op_signal(&a, 0, false);
 assert(a.result == -ECANCELED);
 wmt_lib_op_put(&a); assert(!wmt_lib_set_current_op(&gDevWmt, NULL));
 wmt_lib_op_worker_done(&a); assert(!freed && a.wmt_refs == 1);
 wmt_lib_op_put(pin); assert(freed == 1 && !wmt_lib_get_current_op(&gDevWmt));
 reset(); gPsPendingOps = 1; gPsOpBusy = false;
 assert(DISABLE_PSM_MONITOR() == -EBUSY && !disables && !gPsOpBusy);
 assert(!pthread_mutex_trylock(&psm_lock)); pthread_mutex_unlock(&psm_lock);
 gPsPendingOps = 0; wake_error = -EIO;
 assert(DISABLE_PSM_MONITOR() == -EIO && !gPsOpBusy);
 assert(!pthread_mutex_trylock(&psm_lock)); pthread_mutex_unlock(&psm_lock);
 wake_error = 0; assert(!DISABLE_PSM_MONITOR() && gPsOpBusy);
 wmt_lib_psm_lock_release();
 puts("WMT actual-C ownership: success/timeout/interruption/reset/queue failure/async/policy/wake failure passed");
}
'''
    with tempfile.TemporaryDirectory(prefix="z1-wmt-lifetime-") as tmp:
        binary = Path(tmp) / "test"
        subprocess.run(["cc", "-pthread", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", str(binary)],
                       input=fixture + functions + main, text=True, check=True)
        subprocess.run([binary], check=True)
    # Guard lock/wakeup integration and reset/worker reference release sites.
    assert "if (!gPsOpBusy && !gPsPendingOps)" in source
    assert source.count("wmt_lib_op_worker_done(pOp);") == 4
    assert "cancel_work_sync(&gPsResumeWork);" in source
    assert "iResult = (WMT_OPID_EXIT == pOp->op.opId);" in source


if __name__ == "__main__":
    import sys
    run(Path(sys.argv[1]))
