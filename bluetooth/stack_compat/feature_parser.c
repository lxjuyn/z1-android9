/* Pinned Pie binary backport; ABI: BT_HDR uses four uint16_t fields.
 * Kept freestanding so the exact injected ARM code can also be tested in QEMU.
 * z1_release resolves the binary's existing buffer_allocator, not libc free.
 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int usize;
typedef struct { u16 event, len, offset, layer_specific; u8 data[]; } BT_HDR;
extern void z1_release(BT_HDR *response);
__attribute__((section(".parser")))
int z1_parse_features(BT_HDR *response, u8 *page, u8 *max_page,
                      u8 (*features)[8], usize count)
{
    int valid = 0;
    /* Reset the capability cache on every new controller startup. */
    if (*page == 0) {
        *max_page = 0;
        for (usize i = 0; i < count; ++i)
            for (usize j = 0; j < 8; ++j) features[i][j] = 0;
    }
    if (!response) return 0;
    const u8 *s = response->data + response->offset;
    if (response->len == 16 && s[0] == 0x0e && s[1] == 14 &&
        s[3] == 4 && s[4] == 0x10 && s[5] == 0 &&
        s[6] == *page && s[6] < count && s[7] >= s[6]) {
        *max_page = s[7] < count ? s[7] : count - 1;
        for (usize i = 0; i < 8; ++i) features[*page][i] = s[8 + i];
        valid = 1;
    }
    z1_release(response);
    return valid;
}
