"""Compile the actual driver completion function with a deterministic MMIO shim.

No card access: late IRQs and both DMA poll timeouts are injected in memory.
"""
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'fork_linux/drivers/mmc/host/mtk-sd.c'


def function(source, name):
    start = re.search(r'^static [^\n]*\b' + name + r'\(', source, re.M).start()
    begin = source.index('{', start)
    depth = 1
    end = begin + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def test_actual_completion_error_matrix(tmp_path):
    source = SOURCE.read_text()
    names = ['MSDC_INT', 'MSDC_INTEN', 'MSDC_DMA_CTRL', 'MSDC_DMA_CFG',
             'MSDC_DMA_CTRL_STOP', 'MSDC_DMA_CFG_STS', 'REQ_DAT_ERR']
    names += re.findall(r'^#define (MSDC_INT_\w+)\s', source, re.M)
    defines = '\n'.join(re.search(r'^#define ' + name + r'\s+.*$', source, re.M)[0]
                        for name in names)
    c_source = HARNESS + '\n' + defines + r'''
static const u32 data_ints_mask = MSDC_INT_XFER_COMPL | MSDC_INT_DATTMO |
    MSDC_INT_DATCRCERR | MSDC_INT_DMA_BDCSERR | MSDC_INT_DMA_GPDCSERR |
    MSDC_INT_DMA_PROTECT;
static bool msdc_is_mt6572_emmc(struct msdc_host *host) { return host->emmc; }
static u32 readl(void *reg) { return *(u32 *)reg; }
static void writel(u32 value, void *reg) {
    if (reg == active_host->base + MSDC_INT) *(u32 *)reg &= ~value;
    else *(u32 *)reg = value;
}
static void sdr_clr_bits(void *reg, u32 value) { *(u32 *)reg &= ~value; }
static void sdr_set_field(void *reg, u32 mask, u32 value) {
    if (reg == active_host->base + MSDC_DMA_CTRL) {
        assert(value == 1 && mask == MSDC_DMA_CTRL_STOP);
        stop_count++;
    }
}
static int poll(void *reg, u32 *value) {
    poll_count++;
    if (active_host->emmc)
        assert(!(*(u32 *)(active_host->base + MSDC_INTEN) & data_ints_mask));
    assert(reg == active_host->base +
        (poll_count == 1 ? MSDC_DMA_CTRL : MSDC_DMA_CFG));
    if (poll_count == 2) *(u32 *)(active_host->base + MSDC_INT) |= late_events;
    *value = 0;
    return (poll_failure & (1u << (poll_count - 1))) ? -ETIMEDOUT : 0;
}
#define readl_poll_timeout_atomic(reg, val, cond, delay, limit) poll(reg, &(val))
static int msdc_recover_hw(struct msdc_host *host) {
    assert(host == active_host); recover_count++; return 0;
}
static void msdc_arm_timeout(struct msdc_host *host) {
    assert(host == active_host && host->data); arm_timeout_count++;
}
static void msdc_data_xfer_next(struct msdc_host *host, struct mmc_request *mrq) {
    assert(host == active_host && mrq == host->mrq && !host->data);
    next_count++;
}
''' + function(source, 'msdc_data_xfer_done') + MAIN
    harness = tmp_path / 'dma_completion.c'
    harness.write_text(c_source)
    executable = tmp_path / 'dma_completion'
    subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                    '-O2', str(harness), '-o', str(executable)], check=True)
    result = subprocess.run([str(executable)], check=True, capture_output=True, text=True)
    assert 'DMA completion matrix passed' in result.stdout


HARNESS = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
#define BIT(n) (1U << (n))
struct mmc_command { int error; unsigned int opcode; };
struct mmc_data {
    struct mmc_command *stop;
    unsigned int bytes_xfered, blocks, blksz;
    int error;
};
struct mmc_request { struct mmc_command *cmd; };
struct msdc_host {
    void *base, *dev;
    int lock;
    unsigned int error;
    bool emmc;
    struct mmc_data *data;
    struct mmc_request *mrq;
};
static struct msdc_host *active_host;
static unsigned int late_events, poll_failure;
static int poll_count, stop_count, recover_count, arm_timeout_count, next_count;
#define spin_lock_irqsave(lock, flags) do { (void)(lock); (flags) = 0; } while (0)
#define spin_unlock_irqrestore(lock, flags) do { (void)(lock); (void)(flags); } while (0)
#define dev_dbg(...) do {} while (0)
#define dev_err_ratelimited(...) do {} while (0)
#define dev_warn_ratelimited(...) do {} while (0)
'''

MAIN = r'''
static void run_case(bool emmc, u32 events, u32 late, unsigned int timeout,
                     int stop_error, int prior_error, int expected_error,
                     bool completed, bool success) {
    u32 registers[256] = {0};
    struct mmc_command cmd = { .opcode = 18 }, stop = { .error = stop_error };
    struct mmc_data data = { .stop = &stop, .blocks = 8, .blksz = 512,
                            .bytes_xfered = 99, .error = prior_error };
    if (stop_error == 1) data.stop = NULL;
    struct mmc_request mrq = { .cmd = &cmd }, other = { .cmd = &cmd };
    struct msdc_host host = { .base = registers, .emmc = emmc,
                              .mrq = &mrq, .data = &data };
    bool extra_reset = completed && (timeout & 2u);
    bool retained = extra_reset && (timeout & 4u);
    bool finished = completed && !retained;
    active_host = &host;
    poll_count = stop_count = recover_count = arm_timeout_count = next_count = 0;
    late_events = late; poll_failure = timeout;
    *(u32 *)(host.base + MSDC_INTEN) = data_ints_mask | MSDC_INT_SDIOIRQ;
    *(u32 *)(host.base + MSDC_INT) = MSDC_INT_SDIOIRQ;
    /* A stale request snapshot cannot claim another request's data. */
    msdc_data_xfer_done(&host, events, &other, &data);
    assert(stop_count == 0 && host.data == &data);
    struct mmc_data stale = data;
    msdc_data_xfer_done(&host, events, &mrq, &stale);
    assert(stop_count == 0 && host.data == &data);
    msdc_data_xfer_done(&host, events, &mrq, &data);
    assert(data.error == expected_error);
    assert(stop_count == completed && next_count == finished);
    assert(poll_count == (completed ? (extra_reset ? 3 : 2) : 0));
    assert(recover_count == (retained ? 1 : extra_reset ? 2 : (completed && !success)));
    assert(arm_timeout_count == retained);
    assert(data.bytes_xfered == (completed ? (success ? 4096 : 0) : 99));
    assert(host.error == ((completed && !success) ? REQ_DAT_ERR : 0));
    if (finished) {
        assert(!host.data);
        assert(*(u32 *)(host.base + MSDC_INTEN) == MSDC_INT_SDIOIRQ);
        if (emmc) assert(*(u32 *)(host.base + MSDC_INT) == MSDC_INT_SDIOIRQ);
        /* Duplicate IRQ/software timeout must never stop or finish again. */
        msdc_data_xfer_done(&host, events, &mrq, &data);
        assert(next_count == 1 && stop_count == 1);
    } else assert(host.data == &data);
}
int main(void) {
    const u32 bits[] = { MSDC_INT_XFER_COMPL, MSDC_INT_DATTMO,
        MSDC_INT_DATCRCERR, MSDC_INT_DMA_BDCSERR,
        MSDC_INT_DMA_GPDCSERR, MSDC_INT_DMA_PROTECT };
    unsigned int cases = 0;
    for (unsigned int mask = 0; mask < 64; mask++) {
        u32 events = 0;
        for (unsigned int n = 0; n < 6; n++) if (mask & (1u << n)) events |= bits[n];
        for (unsigned int late_mask = 0; late_mask < 64; late_mask++) {
            u32 late = 0;
            for (unsigned int n = 0; n < 6; n++)
                if (late_mask & (1u << n)) late |= bits[n];
            for (unsigned int timeout = 0; timeout < 4; timeout++) {
                for (unsigned int stopped = 0; stopped < 3; stopped++) {
                    int stop_error = stopped == 1 ? -EILSEQ : stopped == 2 ? -EIO : 0;
                    bool completed = events || stopped;
                    u32 all = events | (completed ? late : 0);
                    int expected = 0;
                    if (completed) {
                        if ((all & MSDC_INT_DATTMO) || timeout) expected = -ETIMEDOUT;
                        else if (all & (bits[3] | bits[4] | bits[5])) expected = -EIO;
                        else if (all & MSDC_INT_DATCRCERR) expected = -EILSEQ;
                        else expected = stop_error;
                    }
                    run_case(true, events, late, timeout, stop_error, 0, expected,
                             completed, completed && !expected);
                    cases++;
                }
            }
        }
    }
    run_case(true, MSDC_INT_XFER_COMPL, 0, 0, 0, -EIO, -EIO, true, false);
    run_case(true, MSDC_INT_XFER_COMPL, 0, 0, -EILSEQ, -EIO, -EIO, true, false);
    run_case(true, MSDC_INT_XFER_COMPL, 0, 0, 1, 0, 0, true, true);
    run_case(true, MSDC_INT_DMA_BDCSERR, 0, 0, 1, 0, -EIO, true, false);
    /* Generic SD/SDIO behavior is retained; stop-only ownership is fixed. */
    run_case(false, MSDC_INT_XFER_COMPL, 0, 0, 0, 0, 0, true, true);
    run_case(false, MSDC_INT_DATTMO, 0, 0, 0, 0, -ETIMEDOUT, true, false);
    run_case(false, MSDC_INT_DATCRCERR, 0, 0, 0, 0, -EILSEQ, true, false);
    run_case(false, MSDC_INT_XFER_COMPL | MSDC_INT_DATCRCERR,
             0, 0, 0, 0, 0, true, true);
    run_case(false, 0, 0, 0, -EILSEQ, 0, -EILSEQ, true, false);
    run_case(true, MSDC_INT_XFER_COMPL, 0, 6, 0, 0, -ETIMEDOUT, true, false);
    run_case(true, MSDC_INT_XFER_COMPL, 0, 7, 0, 0, -ETIMEDOUT, true, false);
    printf("DMA completion matrix passed: %u cases plus boundary checks\n", cases);
    return 0;
}
'''
