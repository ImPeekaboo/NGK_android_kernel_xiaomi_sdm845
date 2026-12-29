#!/bin/bash
# GitHub Actions container only. Never invoke this on the Android device.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true || $(hostname) == ngk-actions ]]
[[ $(uname -s)/$(uname -m) == Linux/x86_64 ]]
[[ -d /src/.git && -d /proton/bin && -w /out && $(id -u) != 0 ]]
[[ -z $(ls -A /out) ]]
for dir in /src /proton /addon; do test ! -w "$dir"; done
umask 022
mkdir -m 700 /tmp/home
export PATH=/proton/bin:/addon/usr/bin:/usr/bin:/bin
export LD_LIBRARY_PATH=/proton/lib
export KBUILD_BUILD_USER=ngk-ci KBUILD_BUILD_HOST=github-actions ARCH=arm64
cd /src

# The baseline already contains the exact 10.3.7 firmware and NSE DTS copies.
# Check them instead of altering source or building the three other variants.
python3 ci/verify-ngk.py variant
test "$(git -C KernelSU rev-parse --is-shallow-repository)" = false
test "$(git -C drivers/kernelsu rev-parse HEAD)" = 6803643e19e2e6e8287f96461aabb93bdd6c47fa
test "$(gcc -dumpversion)" = 12
make --version | grep '^GNU Make 4\.3$'
clang --version | grep -F '13.0.0'
for prefix in aarch64-linux-gnu- arm-linux-gnueabi-; do
  for tool in as ld; do
    test "$(command -v "$prefix$tool")" = "/proton/bin/$prefix$tool"
    "$prefix$tool" --version | grep -F '2.36.1'
  done
done
dpkg-query -W -f='${Package}=${Version}\n'

# Match the successful baseline: GNU cross prefixes, default linker, no LLVM/IAS
# or LTO overrides. Host -B keeps Proton's host linker out of the host build.
args=(O=/out ARCH=arm64 CC=clang
      'HOSTCC=/usr/bin/gcc -B/usr/bin/' 'HOSTCXX=/usr/bin/g++ -B/usr/bin/'
      CROSS_COMPILE=/proton/bin/aarch64-linux-gnu-
      CROSS_COMPILE_ARM32=/proton/bin/arm-linux-gnueabi- V=1)
make "${args[@]}" nogravity_defconfig </dev/null
cp /out/.config /tmp/config.before
python3 ci/verify-ngk.py config
make -j2 "${args[@]}" all </dev/null
cmp /tmp/config.before /out/.config
python3 ci/verify-ngk.py outputs
test -z "$(git status --porcelain)"
test -z "$(git -C KernelSU status --porcelain)"
echo 'Compile/link and static output checks passed. Boot/runtime not tested.'
