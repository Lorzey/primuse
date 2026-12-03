#!/usr/bin/env python3
"""个人构建必须打的源码补丁。

不是所有差异都能在工程配置层解决：有些代码在缺少 entitlement 时会在运行时
抛 Objective-C 异常、Swift 接不住、进程当场退出。这类只能改源码。

做法是插一个编译开关 `PRIMUSE_PERSONAL_BUILD`（由
prepare_personal_build.py 写进 SWIFT_ACTIVE_COMPILATION_CONDITIONS），
让个人构建走「不可用」分支，App Store 构建行为完全不变。

注意：不能用 SecTaskCreateFromSelf 这类 API 在运行时判断——它们是 macOS
专有的，iOS 上链接不到，会直接编译失败（已踩过）。

每个补丁是「精确字符串替换 + 幂等」：跑第二遍会跳过，上游改了这段文字
会报错停下，而不是悄悄改坏。用法：

    python3 personal-build/swift_patches.py --root .        # 应用
    python3 personal-build/swift_patches.py --root . --check # 只检查
"""

from __future__ import annotations

import argparse
import pathlib
import sys

CLOUDKIT_FILE = "Primuse/Services/Cloud/CloudKitRuntime.swift"

PATCHES = [
    {
        "name": "个人构建在构造 CKContainer 之前直接判为不可用",
        "file": CLOUDKIT_FILE,
        "old": """        false
        #elseif os(macOS)""",
        "new": """        false
        #elseif PRIMUSE_PERSONAL_BUILD
        // 个人签名（侧载）构建没有 iCloud entitlement。此时
        // CKContainer(identifier:) 会抛 Objective-C 异常，Swift 捕获不到，
        // 进程被直接终止 —— 表现就是「装上了，一打开就闪退」。
        // 这里用编译开关挡在构造之前，正式包行为不变。
        false
        #elseif os(macOS)""",
        "marker": "PRIMUSE_PERSONAL_BUILD",
        "why": "iOS 上无法在运行时读自己的 entitlement，只能靠编译开关。",
    },
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    root = pathlib.Path(args.root)
    pending = 0
    failed = 0

    for patch in PATCHES:
        path = root / patch["file"]
        if not path.exists():
            print(f"[缺失] {patch['file']}")
            failed += 1
            continue
        text = path.read_text(encoding="utf-8")
        if patch["marker"] in text:
            print(f"[已应用] {patch['name']}")
            continue
        if patch["old"] not in text:
            print(f"[冲突] {patch['name']} —— 上游这段代码已变，需要人工看一遍")
            failed += 1
            continue
        pending += 1
        if args.check:
            print(f"[待应用] {patch['name']}")
            continue
        path.write_text(text.replace(patch["old"], patch["new"], 1), encoding="utf-8")
        print(f"[已应用] {patch['name']}")

    if failed:
        print(f"\n{failed} 个补丁无法应用", file=sys.stderr)
        return 1
    if args.check and pending:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
