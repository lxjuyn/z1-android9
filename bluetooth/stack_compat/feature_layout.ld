ENTRY(z1_parse_features)
z1_allocator_slot = 0x3dfe2c;
z1_later_end = 0x91084;
z1_future_new_immediate = 0x1b2d95;
z1_startup_epilogue = 0x91346;
z1_first_continue = 0x90f58;
SECTIONS {
 . = 0x90f36; .first : { *(.first) }
 . = 0x91068; .call_later : { *(.call_later) }
 . = 0x1125c8; .parser : { *(.parser) }
 .release : { *(.release) }
 .later : { *(.later) }
 /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment) *(.note*) *(.text) }
}
ASSERT(SIZEOF(.first) <= 0x22, "first-page hook overflow")
ASSERT(ADDR(.later) + SIZEOF(.later) <= 0x1126b8, "parser slot overflow")
ASSERT(SIZEOF(.call_later) == 4, "later-page call width")
