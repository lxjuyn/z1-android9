/* Execute the actual patched ELF instructions under qemu-arm, at two ASLR
 * bases. Only allocator/future and hook continuation endpoints are mocked. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <setjmp.h>
#include <unistd.h>
typedef struct { uint16_t event, len, offset, layer; uint8_t data[64]; } Reply;
typedef int (*Parser)(Reply*,uint8_t*,uint8_t*,uint8_t(*)[8],unsigned);
static int frees, path;
static unsigned cap0,cap1,cap4;
static jmp_buf jb;
static void release(void *r) { assert(r); ++frees; }
static void *alloc_table[] = {NULL, release};
__attribute__((used)) static void capture(unsigned r0,unsigned r1,unsigned r4,unsigned which) {
    cap0=r0;cap1=r1;cap4=r4;path=which;longjmp(jb,1);
}
#define CAPTURE(name, number) \
__attribute__((naked)) static void name(void) { \
    __asm__("mov r2,r4\nmovs r3,#" #number "\nb capture"); }
CAPTURE(first_ok,1)
CAPTURE(first_fail,2)
CAPTURE(later_ok,3)
CAPTURE(later_fail,4)
static unsigned future_calls;
static uintptr_t future(void *value) { assert(value==NULL); ++future_calls; return 0xabcd1234; }
__attribute__((naked)) static void enter(unsigned ok,unsigned page,uint8_t *max,void *entry) {
    __asm__("push {r4-r11,lr}\nsub sp,#164\nstrb.w r1,[sp,#159]\nmov r4,r2\nbx r3");
}
static void jump_stub(uint8_t *p,void *target) {
    if ((uintptr_t)p & 2) { p[0]=0; p[1]=0xbf; p+=2; }
    const uint8_t load[]={0xdf,0xf8,0x00,0xf0};
    memcpy(p,load,4); uintptr_t t=(uintptr_t)target; memcpy(p+4,&t,4);
}
static void run(const uint8_t *file,size_t n,uintptr_t base) {
    uint8_t *mem=mmap((void*)base,0x410000,PROT_READ|PROT_WRITE|PROT_EXEC,
                       MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0);
    assert(mem==(void*)base && n<0x400000);
    memcpy(mem+0x7000,file,0x2fe140);
    *(void**)(mem+0x3dfe2c)=alloc_table;
    Parser parse=(Parser)(mem+0x1125c9);
    Reply r={.len=16,.offset=3};
    uint8_t good[]={0x0e,14,1,4,0x10,0,0,2,0x91,2,3,4,5,6,7,8};
    uint8_t features[3][8], page, max;
    unsigned cases=0;
    for(unsigned req=0;req<5;req++) for(unsigned reported=0;reported<5;reported++)
      for(unsigned highest=0;highest<256;highest++) for(unsigned status=0;status<2;status++) {
        memcpy(r.data+r.offset,good,16);
        r.data[r.offset+6]=reported;r.data[r.offset+7]=highest;r.data[r.offset+5]=status?0x30:0;
        memset(features,0x55,24);page=req;max=99;frees=0;
        int valid=parse(&r,&page,&max,features,3);
        int expected=!status && req==reported && req<3 && highest>=req;
        assert(valid==expected && frees==1 && page==req);
        if(valid) {assert(max==(highest<3?highest:2));assert(!memcmp(features[req],good+8,8));}
        else assert(max==(req==0?0:99));
        if(!req) for(unsigned p=1;p<3;p++) for(unsigned i=0;i<8;i++) assert(features[p][i]==0);
        cases++;
      }
    for(unsigned field=0;field<16;field++) for(unsigned val=0;val<256;val++) {
        memcpy(r.data+r.offset,good,16);r.data[r.offset+field]=val;
        page=1;r.data[r.offset+6]=1;max=99;frees=0;
        int expected=r.data[r.offset]==14 && r.data[r.offset+1]==14 &&
          r.data[r.offset+3]==4 && r.data[r.offset+4]==16 && r.data[r.offset+5]==0 &&
          r.data[r.offset+7]>=1;
        assert(parse(&r,&page,&max,features,3)==expected && frees==1);cases++;
      }
    for(unsigned len=0;len<65;len++) {
        memcpy(r.data+r.offset,good,16);r.len=len;page=0;max=99;frees=0;
        assert(parse(&r,&page,&max,features,3)==(len==16) && frees==1);cases++;
    }
    r.len=16;page=1;max=99;frees=0;
    assert(!parse(&r,&page,&max,features,0) && frees==1 && max==99);
    page=0;max=99;frees=0;memset(features,0x55,24);
    assert(!parse(NULL,&page,&max,features,3) && frees==0 && max==0);
    for(unsigned p=0;p<3;p++) for(unsigned i=0;i<8;i++) assert(!features[p][i]);
    /* Actual BL callsite and first-page result branches. */
    jump_stub(mem+0x90f58,first_ok);jump_stub(mem+0x91346,first_fail);
    jump_stub(mem+0x9106c,later_ok);jump_stub(mem+0x91084,later_fail);
    jump_stub(mem+0x1b2d94,future);
    __builtin___clear_cache((char*)mem,(char*)mem+0x410000);
    for(unsigned ok=0;ok<2;ok++) {
        max=2;future_calls=0;path=0;
        if(!setjmp(jb)) enter(ok,0,&max,mem+0x90f37);
        assert(path==(ok?1:2));
        if(ok) assert(cap4==0 && future_calls==0);
        else assert(cap0==0xabcd1234 && future_calls==1);
        for(unsigned req=1;req<3;req++) {
            max=2;path=0;
            if(!setjmp(jb)) enter(ok,req,&max,mem+0x91069);
            assert(path==(ok?3:4));assert(cap1==(ok?req:req-1));assert(max==(ok?2:req-1));
        }
    }
    printf("ASLR base 0x%lx: %u parser cases + null/count-zero + 6 controller paths OK\n",(unsigned long)base,cases);
    assert(!munmap(mem,0x410000));
}
int main(int argc,char **argv) {
    assert(argc==2);FILE *f=fopen(argv[1],"rb");assert(f);
    fseek(f,0,SEEK_END);long n=ftell(f);rewind(f);uint8_t *data=malloc(n);assert(data);
    assert(fread(data,1,n,f)==(size_t)n);fclose(f);
    run(data,n,0x10000000);run(data,n,0x50000000);free(data);return 0;
}
