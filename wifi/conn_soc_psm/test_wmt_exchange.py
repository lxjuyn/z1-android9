#!/usr/bin/env python3
"""Run real opfunc_pwr_sv C against TX/RX faults; verify STP callbacks."""
from pathlib import Path
import re
import subprocess
import tempfile
from test_wmt_lifetime import function


def run(root):
    core = (Path(root) / 'conn_soc/core/wmt_core.c').read_text()
    arrays = '\n'.join(re.findall(r'static const UINT8 WMT_(?:SLEEP|WAKEUP|HOST_AWAKE)_(?:CMD|EVT)\[\] = [^;]+;', core))
    actual = function(core, 'static INT32 opfunc_pwr_sv(P_WMT_OP pWmtOp)')
    func = function(core, 'INT32 wmt_core_func_ctrl_cmd(ENUM_WMTDRV_TYPE_T type, MTK_WCN_BOOL fgEn)')
    fixture = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <stdarg.h>
#define INT32 int
#define UINT32 unsigned
#define UINT8 unsigned char
#define SIZE_T uintptr_t
#define PUINT8 unsigned char *
#define PVOID void *
#define ENUM_WMTDRV_TYPE_T int
#define MTK_WCN_BOOL int
#define MTK_WCN_BOOL_FALSE 0
#define MTK_WCN_BOOL_TRUE 1
#define WMT_FUNC_CTRL_ON 1
#define WMT_HDR_LEN 4U
#define WMT_FLAG_LEN 1
#define WMT_FUNC_CTRL_PARAM_LEN 1
#define WMT_STS_LEN 1
#define PKT_TYPE_CMD 1
#define PKT_TYPE_EVENT 2
#define OPCODE_FUNC_CTRL 6
#define osal_memset memset
#define osal_sizeof sizeof
typedef struct { UINT8 eType, eOpCode; uint16_t u2SduLen; UINT8 aucParam[32]; } WMT_PKT;
typedef struct { uintptr_t au4OpData[8]; } Op, *P_WMT_OP;
#define SLEEP 0
#define WAKEUP 1
#define HOST_AWAKE 2
#define ROLL_BACK 3
#define STP_PSM_MAX_ACTION 4
#define WMTDRV_TYPE_WMT 4
#define WMT_TASK_INDX 4
#define WMT_CTRL_EVT_PARSER 1
#define WMT_CTRL_EVT_ERR_TRG_ASSERT 2
#define WMT_CTRL_SOC_WAKEUP_CONSYS 3
#define WMT_PSM_RX_TIMEOUT 2000
static void logfn(const char *fmt, ...) { (void)fmt; }
#define WMT_DBG_FUNC logfn
#define WMT_ERR_FUNC logfn
#define WMT_WARN_FUNC logfn
#define osal_memcmp memcmp
static int gPsmExchangeFailed;
static void atomic_set(int *v, int n) { *v = n; }
static int atomic_read(int *v) { return *v; }
static int physical_action, wire_action, fault, callback_action, awake, slept, requests;
static int wmt_lib_ps_chip_wake_req(void) { return physical_action == HOST_AWAKE; }
static void wmt_lib_ps_awake_done(void) { ++awake; }
static void wmt_lib_ps_sleep_done(void) { ++slept; }
static void mtk_wcn_stp_dbg_dump_package(void) {}
static int wmt_core_rx_flush(int task) { (void)task; return 0; }
static int wmt_core_ctrl(int cmd, unsigned long *a, unsigned long *b) {
 (void)a; (void)b;
 if (cmd == WMT_CTRL_SOC_WAKEUP_CONSYS) {
  wire_action = WAKEUP; ++requests; if (fault == 5) return -EIO;
 }
 return 0; /* parser succeeds: it must not turn an RX failure into success */
}
static int wmt_core_tx(const UINT8 *buf, unsigned len, unsigned *written, int raw) {
 (void)raw; ++requests;
 wire_action = buf[4] == 1 ? SLEEP : HOST_AWAKE;
 *written = fault == 2 ? len - 1 : len;
 return fault == 1 ? -EIO : 0;
}
'''
    mocks = r'''
static int wmt_core_rx_timeout(UINT8 *buf, unsigned len, unsigned *read, int timeout) {
 (void)timeout;
 const UINT8 *expected = wire_action == SLEEP ? WMT_SLEEP_EVT :
                         wire_action == WAKEUP ? WMT_WAKEUP_EVT : WMT_HOST_AWAKE_EVT;
 memcpy(buf, expected, len); *read = fault == 4 ? len - 1 : len;
 if (fault == 6) buf[4] ^= 1;
 return fault == 3 ? -ETIMEDOUT : 0;
}
static int wmt_core_rx(UINT8 *buf, unsigned len, unsigned *read) {
 memset(buf, 0, len); buf[0] = PKT_TYPE_EVENT; buf[1] = OPCODE_FUNC_CTRL; buf[2] = 1;
 *read = fault == 4 ? len - 1 : len;
 if (fault == 6) buf[0] = 0;
 if (fault == 7) buf[1] = 0;
 if (fault == 8) buf[2] = 0;
 if (fault == 9) buf[4] = 1;
 return fault == 3 ? -ETIMEDOUT : 0;
}
static int callback(int action) { callback_action = action; return 0; }
'''
    main = r'''
int main(void) {
 (void)WMT_WAKEUP_CMD;
 for (int action = SLEEP; action <= HOST_AWAKE; ++action) {
  for (fault = 0; fault <= 6; ++fault) {
   if (action == WAKEUP && (fault == 1 || fault == 2)) continue;
   if (action != WAKEUP && fault == 5) continue;
   physical_action = action; wire_action = -1; callback_action = -1;
   awake = slept = requests = 0;
   Op op = {0}; op.au4OpData[0] = action; op.au4OpData[1] = (uintptr_t)callback;
   int ret = opfunc_pwr_sv(&op);
   assert(requests > 0);
   if (fault) {
    assert(ret < 0 && callback_action == ROLL_BACK);
    assert(gPsmExchangeFailed && !awake && !slept);
   } else {
    assert(ret == 0 && callback_action == action && !gPsmExchangeFailed);
    assert(action == SLEEP ? slept == 1 : awake == 1);
   }
  }
 }
 gPsmExchangeFailed = 1; requests = 0; fault = 0;
 assert(wmt_core_func_ctrl_cmd(0, 1) < 0 && !requests);
 gPsmExchangeFailed = 0;
 for (fault = 0; fault <= 9; ++fault) {
  if (fault == 5) continue;
  int ret = wmt_core_func_ctrl_cmd(0, 1);
  assert(fault ? ret < 0 : ret == 0);
 }
 puts("WMT actual-C PSM exchange: TX/short-TX/RX/short-RX/mismatch/BTIF faults passed");
}
'''
    with tempfile.TemporaryDirectory(prefix='z1-wmt-exchange-') as tmp:
        binary = Path(tmp) / 'test'
        subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-x', 'c', '-', '-o', str(binary)],
                       input=fixture + arrays + mocks + actual + func + main, text=True, check=True)
        subprocess.run([binary], check=True)
    func = function(core, 'INT32 wmt_core_func_ctrl_cmd(ENUM_WMTDRV_TYPE_T type, MTK_WCN_BOOL fgEn)')
    assert func.index('atomic_read(&gPsmExchangeFailed)') < func.index('wmt_core_tx(')
    assert 'atomic_set(&gPsmExchangeFailed, 0);' in core


if __name__ == '__main__':
    import sys
    run(Path(sys.argv[1]))
