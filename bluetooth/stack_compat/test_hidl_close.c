/* Execute the actual HIDL close and Shutdown code, including NULL and
 * non-NULL std::function invokers, and sequential service-death cleanup. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
static unsigned unlinks,closes,deletes;
static void unlink_cb(void *self,void *recipient) {assert(self&&recipient);++unlinks;}
static void close_cb(void *self) {assert(self);++closes;}
static void delete_cb(void *self) {assert(self);++deletes;}
static void jump_stub(uint8_t *p,void *target) {
    /* Imported PLT entries are ARM state (the callers use BLX). */
    assert(!((uintptr_t)p&3));
    const uint8_t load[]={0x04,0xf0,0x1f,0xe5};memcpy(p,load,4);
    uintptr_t t=(uintptr_t)target;memcpy(p+4,&t,4);
}
static void run(const uint8_t *file,uintptr_t base) {
    uint8_t *mem=mmap((void*)base,0x10000,PROT_READ|PROT_WRITE|PROT_EXEC,
        MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0);
    assert(mem==(void*)base);memcpy(mem,file,0xad90);
    /* Log is irrelevant; retain actual close/Shutdown code and globals. */
    const uint8_t ret[]={0x1e,0xff,0x2f,0xe1}; /* ARM bx lr */
    memcpy(mem+0x3e28,ret,4);
    jump_stub(mem+0x3e58,mem+0x5e51);
    jump_stub(mem+0x4128,close_cb);
    void *callback_vtable[7]={0};callback_vtable[6]=unlink_cb;
    void *callback_object[]={callback_vtable};
    void *vendor_vtable[]={NULL,delete_cb};void *vendor_object[]={vendor_vtable};
    void **global=(void**)(mem+0xd008);
    uint8_t object[64]={0}, result[32];
    typedef void (*Close)(void*,void*);
    Close invoke=(Close)(mem+0x4a1d);
    __builtin___clear_cache((char*)mem,(char*)mem+0x10000);
    unlinks=closes=deletes=0;
    /* Before initialize: empty unlink + no VendorInterface. */
    *global=NULL;invoke(result,object);assert(!unlinks&&!closes&&!deletes);
    /* Failed initialize before unlink assignment, but vendor exists. */
    *global=vendor_object;invoke(result,object);
    assert(!unlinks&&closes==1&&deletes==1&&!*global);
    invoke(result,object);assert(closes==1&&deletes==1);
    /* Normal initialize and close, followed by death-recipient close again. */
    memcpy(object+24,&(void*){callback_object},sizeof(void*));
    *global=vendor_object;invoke(result,object);
    assert(unlinks==1&&closes==2&&deletes==2&&!*global);
    invoke(result,object);assert(unlinks==2&&closes==2&&deletes==2);
    printf("HIDL base 0x%lx: before-init, failed-init, normal and repeated close OK\n",(unsigned long)base);
    assert(!munmap(mem,0x10000));
}
int main(int argc,char **argv) {
    assert(argc==2);FILE *f=fopen(argv[1],"rb");assert(f);
    fseek(f,0,SEEK_END);long n=ftell(f);rewind(f);assert(n>0xad90);
    uint8_t *data=malloc(n);assert(data);assert(fread(data,1,n,f)==(size_t)n);fclose(f);
    run(data,0x10000000);run(data,0x50000000);free(data);return 0;
}
