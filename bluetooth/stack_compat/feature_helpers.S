/* All addresses are virtual addresses in pinned libbluetooth d49256ef... .
 * PC-relative allocator lookup preserves ASLR. No new dynamic relocations.
 */
.syntax unified
.thumb
.section .release,"ax",%progbits
.thumb_func
.global z1_release
z1_release:
    ldr r1, 1f
0:  add r1, pc
    ldr r1, [r1]
    ldr r1, [r1, #4]
    bx r1
    .balign 4
1:  .word z1_allocator_slot - (0b + 4)

/* The existing later-page caller keeps its page counter at sp+159 and the
 * validated maximum in *r4. On failure stop before issuing another HCI command.
 */
.section .later,"ax",%progbits
.thumb_func
.global z1_later_result
z1_later_result:
    cmp r0, #0
    ldrb.w r1, [sp, #159]
    bne 2f
    subs r1, #1
    strb r1, [r4]
    b.w z1_later_end
2:  bx lr

/* Replace controller's mandatory-page CHECK block. The parser has already
 * checked the requested page equals zero. FUTURE_FAIL is NULL; retain the
 * original stack-canary epilogue and the remaining capability security gates.
 */
.section .first,"ax",%progbits
.thumb_func
.global z1_first_result
z1_first_result:
    cmp r0, #0
    bne 3f
    movs r0, #0
    bl z1_future_new_immediate
    b.w z1_startup_epilogue
3:  ldrb.w r4, [sp, #159]
    b.w z1_first_continue

.section .call_later,"ax",%progbits
.thumb_func
.global z1_call_later
z1_call_later:
    bl z1_later_result
