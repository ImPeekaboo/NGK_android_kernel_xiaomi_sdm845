"""Read-only CI checks. This script never invokes a compiler or modifies source."""
from collections import Counter
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import sys
import zlib

SRC = Path(__file__).resolve().parent.parent
OUT = Path('/out')


def need(ok, message):
    if not ok:
        raise SystemExit(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dependency():
    driver = SRC / 'KernelSU'

    def git(*args):
        return subprocess.check_output(['git', '-C', str(driver), *args], text=True).strip()

    need(git('rev-parse', '--is-shallow-repository') == 'false', 'Shallow BakaSU history')
    need(git('rev-parse', 'HEAD') == '61e2ce83055e015e97e1e0f5b303b060b6c6a01f',
         'Unexpected BakaSU commit')
    need(git('rev-parse', 'HEAD^{tree}') == 'f458693be1096b4a55ec5341b4daa8b700f45363',
         'Unexpected BakaSU tree')
    count = int(git('rev-list', '--count', 'HEAD'))
    kbuild = (driver / 'kernel/Kbuild').read_text()
    need('KSU_VERSION := $(shell expr 30000 + $(KSU_LOCAL_VERSION) + 700)' in kbuild,
         'BakaSU version formula changed')
    need(count == 4513 and 30000 + count + 700 == 35213, 'Unexpected driver version code')
    uapi = (driver / 'uapi/supercall.h').read_text()
    need(re.search(r'KERNEL_SU_UAPI_VERSION\s*=\s*5;', uapi),
         'Driver UAPI must match installed v4.2.0-rc3 Manager UAPI 5')
    need('DEFINE_KSU_UAPI_CONST(__u32, EVENT_SERVICES, 4)' in uapi,
         'Missing UAPI 5 service event')
    dispatch = (driver / 'kernel/supercall/dispatch.c').read_text()
    need('case EVENT_SERVICES:' in dispatch and 'services_started = true;' in dispatch,
         'Missing UAPI 5 service handler; changing version numbers alone is insufficient')
    susfs = (SRC / 'include/linux/susfs.h').read_text()
    need(re.search(r'^#define SUSFS_VERSION\s+"v2\.3\.0"$', susfs, re.M),
         'Unexpected SuSFS backport version')
    print('BakaSU dependency verified: 61e2ce83 version code 35213 UAPI 5; SuSFS v2.3.0')


def variant():
    for folder, destination in (
        ('firmware/touch_fw_variant/10.3.7', 'firmware'),
        ('arch/arm64/boot/dts/qcom/SE_NSE/NSE', 'arch/arm64/boot/dts/qcom'),
    ):
        files = sorted(p for p in (SRC / folder).iterdir() if p.is_file())
        need(bool(files), f'No variant inputs in {folder}')
        for path in files:
            need(path.read_bytes() == (SRC / destination / path.name).read_bytes(),
                 f'Variant differs: {path.name}')
            print('10.3.7-NSE', path.name, sha(path.read_bytes()))


def directives(text):
    result = {}
    for line in text.splitlines():
        match = re.fullmatch(r'(CONFIG_\w+)=(.*)', line)
        disabled = re.fullmatch(r'# (CONFIG_\w+) is not set', line)
        if match or disabled:
            key, value = (match[1], match[2]) if match else (disabled[1], 'n')
            need(key not in result, f'Duplicate {key}')
            result[key] = value
    return result


def config():
    cfg = directives((OUT / '.config').read_text())
    original = directives((SRC / 'arch/arm64/configs/nogravity_defconfig').read_text())
    enabled = '''ARM64 ARM64_4K_PAGES ARCH_SDM845 MACH_XIAOMI_E10
        WIREGUARD MODULES MODVERSIONS COMPAT_VDSO KALLSYMS
        BUILD_ARM64_APPENDED_DTB_IMAGE BUILD_ARM64_KERNEL_COMPRESSION_GZIP'''.split()
    for key in enabled:
        need(cfg.get('CONFIG_' + key) == 'y', f'Required CONFIG_{key}=y')
    for key in '''KALLSYMS_ALL KSU_TRACEPOINT_HOOK KSU_MANUAL_HOOK
        MACH_XIAOMI_E1N BUILD_ARM64_DT_OVERLAY IKHEADERS STACK_VALIDATION'''.split():
        need(cfg.get('CONFIG_' + key, 'n') == 'n', f'Unexpected CONFIG_{key}')
    for key, value in original.items():
        if key.startswith('CONFIG_KSU'):
            need(cfg.get(key, 'n') == value, f'KSU config mismatch: {key}')
    need(cfg.get('CONFIG_HZ') == '300', 'Unexpected timer frequency')
    need(cfg.get('CONFIG_LOCALVERSION') == '"-NoGravityKernel-v4.5.0"',
         'Unexpected local version')
    for key in sorted(original.keys() | cfg.keys()):
        if original.get(key, 'n') != cfg.get(key, 'n'):
            print('Resolved config delta', key, original.get(key, 'n'), '->', cfg.get(key, 'n'))
    print('Resolved NGK/KSU config checks passed', sha((OUT / '.config').read_bytes()))


# All five Beryllium DTBs from the known-working NGK reference ZIP.
BERYLLIUM = {
    '6aecb9890ef91f34abff6f5289c4d55b2ef56e37915952f56cb830d23a7ed36f',
    '4e5fd11d9a114fc186800da3c71d98dde55883bff22bc4c920369422b8b1144b',
    '71d9047116ecefd0bffd0466eda1e32a8e218ffda7f1b12c7fd0de705efd8469',
    'd1f13e5072d4f5d2834d60391dfe347778b8f1f12325fececfa6a81bd5de8eab',
    '1301703bb12895c786df7cd00e705f2029b3daf9833e9adc6e7b11899fc92e59',
}


def outputs():
    config()
    boot = OUT / 'arch/arm64/boot'
    image, gz, joined = [(boot / name).read_bytes() for name in ('Image', 'Image.gz', 'Image.gz-dtb')]
    need(image[56:60] == b'ARM\x64', 'Invalid ARM64 Image header')
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    need(dec.decompress(gz) == image and dec.eof and not dec.unused_data,
         'Image.gz does not contain the built Image')
    need(joined.startswith(gz), 'Image.gz-dtb does not start with Image.gz')
    data = joined[len(gz):]
    hashes = []
    while data:
        need(len(data) >= 40 and len(hashes) < 128, 'Invalid DTB bounds')
        magic, size = struct.unpack_from('>II', data)
        need(magic == 0xD00DFEED and 40 <= size <= len(data), 'Invalid DTB header')
        hashes.append(sha(data[:size]))
        data = data[size:]
    counts = Counter(hashes)
    need(all(counts[digest] == 1 for digest in BERYLLIUM),
         'Missing, duplicated or modified reference Beryllium DTB')
    symbols = (OUT / 'System.map').read_text().splitlines()
    names = {line.split()[-1] for line in symbols if line.split()}
    for symbol in ('ksu_handle_execveat', 'ksu_handle_setresuid', 'susfs_add_sus_path'):
        need(symbol in names, f'Missing linked symbol {symbol}')
    for relative in ('vmlinux', 'System.map', 'drivers/kernelsu/kernelsu.o',
                     'fs/susfs.o', 'drivers/net/wireguard/wireguard.o'):
        need((OUT / relative).stat().st_size > 0, f'Missing build output {relative}')
    release = (OUT / 'include/config/kernel.release').read_text().strip()
    need(re.fullmatch(r'4\.9\.337-NoGravityKernel-v4\.5\.0[-A-Za-z0-9.+_]*', release),
         'Unexpected kernel release')
    print('Release', release)
    print('Image.gz-dtb', len(joined), sha(joined))
    for index, digest in enumerate(hashes, 1):
        print('DTB', index, digest, 'Beryllium' if digest in BERYLLIUM else 'other')
    print('All five Beryllium DTBs match the reference. No boot/runtime claim.')


if __name__ == '__main__':
    checks = {'dependency': dependency, 'variant': variant, 'config': config, 'outputs': outputs}
    need(len(sys.argv) == 2 and sys.argv[1] in checks,
         'Usage: verify-ngk.py dependency|variant|config|outputs')
    checks[sys.argv[1]]()
