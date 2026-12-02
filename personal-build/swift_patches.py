#!/usr/bin/env python3
"""个人构建必须打的源码补丁。

不是所有差异都能在工程配置层解决：有些代码在缺少 entitlement 时会直接
抛 Objective-C 异常、Swift 接不住、进程当场退出。这类只能改源码。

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
        "name": "Security 在所有平台导入",
        "file": CLOUDKIT_FILE,
        "old": """#if os(macOS)
import Security
#endif""",
        "new": """// Security 在 iOS 上也要用（读自己签名里的 entitlement），不能只在 macOS 下导入。
import Security""",
        # 用独有的注释判断是否已应用，不能拿 import Security 判断：
        # 原来那段 #if os(macOS) 里也有这一行，会误判成已改过。
        "marker": "不能只在 macOS 下导入",
        "why": "iOS 分支也要读签名权限，Security 不能只在 macOS 下导入。",
    },
    {
        "name": "CloudKitRuntime 用签名权限判断，而非默认可用",
        "file": CLOUDKIT_FILE,
        "old": """        #elseif os(macOS)
        guard let task = SecTaskCreateFromSelf(nil),
              let value = SecTaskCopyValueForEntitlement(
                  task,
                  "com.apple.developer.icloud-container-identifiers" as CFString,
                  nil
              ),
              let identifiers = value as? [String] else {
            return false
        }
        return identifiers.contains(containerID)
        #else
        // Installable iOS/tvOS/watchOS builds are signed against the target's
        // entitlement file; an invalid profile is rejected at install/signing.
        true
        #endif""",
        "new": """        #else
        // 个人签名 / 侧载构建会把 iCloud entitlement 裁掉。此时
        // CKContainer(identifier:) 会抛 Objective-C 异常，Swift 捕获不到，
        // 进程直接被终止（表现就是「装上了，一打开就闪退」）。
        // 所以在所有非模拟器平台都先读自己签名里的权限，没有就当作不可用。
        guard let task = SecTaskCreateFromSelf(nil),
              let value = SecTaskCopyValueForEntitlement(
                  task,
                  "com.apple.developer.icloud-container-identifiers" as CFString,
                  nil
              ),
              let identifiers = value as? [String] else {
            return false
        }
        return identifiers.contains(containerID)
        #endif""",
        "marker": "个人签名 / 侧载构建会把 iCloud entitlement 裁掉",
        "why": "上游只在 macOS 上做了权限判断，iOS 直接返回 true。",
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
