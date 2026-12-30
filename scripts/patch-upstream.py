#!/usr/bin/env python3
"""Apply minimal, idempotent compatibility patches to the checked-out upstream fxfall/ZWRT tree.

Current patches:
  1. scripts/ubinize-image.sh:
     Fix `--part <name>=<image>[=<size>]` parsing when `<image>` contains `=`
     (e.g. `root.squashfs+pkg=<hash>` under CONFIG_TARGET_PER_DEVICE_ROOTFS=y,
     used by `Build/ubinize-rootfs-tar` for ZTE ZXHN G7615).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

OLD_UBINIZE_BLOCK = """\t\timage="${part%%=*}"
\t\tif [ "${image#:}" != "$image" ]; then
\t\t\tvoltype=static
\t\t\timage="${image#:}"
\t\tfi
\t\tprev="$part"
\t\tpart="${part#*=}"
\t\t[ "$prev" = "$part" ] && part=
"""

NEW_UBINIZE_BLOCK = """\t\tif [ -f "${part#:}" ]; then
\t\t\timage="$part"
\t\t\tpart=
\t\telse
\t\t\tcand="${part%=*}"
\t\t\tif [ "$cand" != "$part" ] && [ -f "${cand#:}" ]; then
\t\t\t\timage="$cand"
\t\t\t\tpart="${part##*=}"
\t\t\telse
\t\t\t\timage="${part%%=*}"
\t\t\t\tprev="$part"
\t\t\t\tpart="${part#*=}"
\t\t\t\t[ "$prev" = "$part" ] && part=
\t\t\tfi
\t\tfi
\t\tif [ "${image#:}" != "$image" ]; then
\t\t\tvoltype=static
\t\t\timage="${image#:}"
\t\tfi
"""


def patch_ubinize_image(zwrt_dir: Path) -> None:
    target = zwrt_dir / "scripts" / "ubinize-image.sh"
    if not target.is_file():
        raise FileNotFoundError(f"Expected upstream script not found: {target}")

    content = target.read_text(encoding="utf-8")
    if NEW_UBINIZE_BLOCK in content or 'if [ -f "${part#:}" ]; then' in content:
        print(f"[OK] {target} already handles '=' in --part paths; skipping.")
        return

    if OLD_UBINIZE_BLOCK not in content:
        print(
            f"[WARN] {target} no longer matches expected upstream snippet "
            "(upstream may have already refactored it); skipping patch."
        )
        return

    updated = content.replace(OLD_UBINIZE_BLOCK, NEW_UBINIZE_BLOCK, 1)
    target.write_text(updated, encoding="utf-8")
    subprocess.run(["sh", "-n", str(target)], check=True)
    print(f"[OK] Patched {target} to handle '=' in --part image paths (PER_DEVICE_ROOTFS).")


NEW_G7615A_PARTITIONS = """\t\tpartitions {
\t\t\tcompatible = "fixed-partitions";
\t\t\t#address-cells = <1>;
\t\t\t#size-cells = <1>;

\t\t\tpartition@0 {
\t\t\t\tlabel = "u-boot";
\t\t\t\treg = <0x00000000 0x00300000>;
\t\t\t\tread-only;
\t\t\t};

\t\t\tpartition@300000 {
\t\t\t\tlabel = "others";
\t\t\t\treg = <0x00300000 0x00200000>;
\t\t\t\tread-only;
\t\t\t};

\t\t\tpartition@500000 {
\t\t\t\tlabel = "parameter tags";
\t\t\t\treg = <0x00500000 0x00200000>;
\t\t\t\tread-only;
\t\t\t};

\t\t\tpartition@700000 {
\t\t\t\tlabel = "wlan";
\t\t\t\treg = <0x00700000 0x00200000>;
\t\t\t\tread-only;
\t\t\t};

\t\t\tpartition@900000 {
\t\t\t\tlabel = "usercfg";
\t\t\t\treg = <0x00900000 0x00800000>;
\t\t\t\tread-only;
\t\t\t};

\t\t\tpartition@1100000 {
\t\t\t\tlabel = "middle";
\t\t\t\treg = <0x01100000 0x00600000>;
\t\t\t\tread-only;
\t\t\t};

\t\t\tpartition@1700000 {
\t\t\t\tlabel = "kernel";
\t\t\t\treg = <0x01700000 0x00c00000>;
\t\t\t};

\t\t\tpartition@2300000 {
\t\t\t\tcompatible = "linux,ubi";
\t\t\t\tlabel = "rootfs";
\t\t\t\treg = <0x02300000 0x06800000>;
\t\t\t};

\t\t\tpartition@8b00000 {
\t\t\t\tlabel = "rootfs_data";
\t\t\t\treg = <0x08b00000 0x07400000>;
\t\t\t};

\t\t\tpartition@ff00000 {
\t\t\t\tlabel = "bbt_reserved";
\t\t\t\treg = <0x0ff00000 0x00100000>;
\t\t\t\tread-only;
\t\t\t};
\t\t};
"""


def patch_g7615a_fence(zwrt_dir: Path) -> None:
    """G7615A (CMCC): real device /proc/mtd has a 23 MiB read-only identity zone
    (u-boot 3M + others 2M + parameter tags 2M + wlan 2M + usercfg 8M + middle 6M),
    while upstream DTS models a 13 MiB fence (wlan_ext 4M) whose kernel would
    overlap usercfg/middle. Rewrite fixed-partitions to the 23 MiB layout that
    Syzygy prod-single-104 uses on this board: kernel@0x1700000 12M,
    rootfs(UBI)@0x2300000 104M, rootfs_data@0x8b00000 116M, bbt@0xff00000 1M."""
    import re

    target = (
        zwrt_dir
        / "target/linux/zte/files/arch/arm64/boot/dts/zte/zx279132-zte-g7615a.dts"
    )
    if not target.is_file():
        print(f"[WARN] {target} not found; skipping G7615A fence patch.")
        return

    content = target.read_text(encoding="utf-8")
    if 'label = "usercfg";' in content and "0x01700000 0x00c00000" in content:
        print("[OK] G7615A DTS already uses the 23 MiB fence layout; skipping.")
        return

    pat = re.compile(r"\t\tpartitions \{.*?\n\t\t\};\n", re.S)
    new_content, n = pat.subn(NEW_G7615A_PARTITIONS, content, count=1)
    if n != 1:
        raise RuntimeError("G7615A DTS partitions block not found")

    target.write_text(new_content, encoding="utf-8")
    print("[OK] Patched G7615A DTS to the 23 MiB fence layout (kernel@0x1700000).")


def main() -> int:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <zwrt_dir>", file=sys.stderr)
        return 2

    zwrt_dir = Path(sys.argv[1])
    patch_ubinize_image(zwrt_dir)
    patch_g7615a_fence(zwrt_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
