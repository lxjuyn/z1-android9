# R7 Pie Bluetooth binary backports (offline candidates)

The audited `r7-cold-wmt-offline-20261125_165459-gW6GEUuj/system.img`
contains `libbluetooth.so` SHA256 `d49256ef3a4cd9e30a2e70d53ef2a2560c21c5d031830ae927cfdec00c6dc81f`.
Its parser still has fatal checks and a constant page-1 cap at VA `0x11260c`.
It also has the previously audited optional BLE offload skip. The full source
parser/controller patches were never compiled into this ELF.

Run from project root (output paths must not exist):

```sh
python3 z1a9_gpt/scripts/btgps/bt/patch_bluetooth_features.py BASE.so NEW.so
python3 z1a9_gpt/scripts/btgps/bt/patch_bluetooth_hidl_close.py BASE_IMPL.so NEW_IMPL.so
python3 -m pytest -s z1a9_gpt/tests/test_z1_bt_features_binary.py
```

`patch_bluetooth_features.py` builds freestanding Thumb C with NDK r26d/API28,
links the existing-function replacement and both controller hooks at their
verified addresses, and rejects a different base or result SHA256. It changes
no ELF segments/dependencies/relocations and marks the replaced parser's old
EHABI stack description `cantunwind`. The original build-id is retained;
identify the candidate by SHA256. The optional BLE offload skip and existing
encryption-key-size policy remain byte-identical.

The replacement validates event length/opcode/status/requested page/local
capacity/reported maximum, frees every nonnull reply once, and clears stale
capabilities at page zero. Page-zero failure returns FUTURE_FAIL. A rejected
later page stops enumeration at the last validated page. Page-1 failure keeps
LE bits zero. This replaces the hard cap; pages 0/1/2 can now succeed naturally.
It is an equivalent backport of the source parser/controller behavior, without
the source patch's diagnostic logging, not a full libbluetooth rebuild.

The HIDL companion fixes two independently observed/predictable empty-state
abort paths: empty `unlink_cb_` and Shutdown with no VendorInterface. Base
SHA256 `fc701a7209388765c382104e9d85e08bdc92a9af8dfcea8140266c51e4d7e14d`,
result `b423399cb4c658d49f84535533fb3f502ae7820323227dc3a8e3813790cde4fe`.
Only two CBZ low bytes change, retaining normal unlink/Close/delete behavior.
The matching source companions are `stock_patches/z1_bluetooth_close_guard__*.patch`;
apply them alongside (not in place of) the existing BD_ADDR vendor patch.
Their separate JSON records provenance and hashes. They are not added to the
main stock manifest: bluetooth_hci.cc's exact pinned-revision source could not
be fetched on this host; the available LineageOS branch source is documented.
The existing manifest's version gates are therefore not weakened.

QEMU executes the actual patched instructions at two ASLR bases: 16,961 parser
cases per base, null/count-zero cases, all six controller success/failure paths,
and HIDL before-init/failed-init/normal/repeated-close paths. Only external
allocator/future/PLT callbacks and the controller hook endpoints are mocked.
Run with `Z1_BT_FEATURES_BASE=/path/to/d49256ef.so` if the local extraction is
elsewhere. Image-dependent tests skip explicitly when audited binaries are absent.

These tests do not validate concurrent Initialize/Shutdown, real firmware or
Android discovery/pairing. HCI initializationComplete failure still reports
failure; its upper-layer fail-fast policy is not replaced with fake success.
The specified boot image carries an older vendor adapter and installs it over
system `/vendor/lib/libbt-vendor.so`; a later package must update that ramdisk
record as well as system, or the new adapter will not run.
