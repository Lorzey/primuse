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
SIRI_FILE = "Primuse/Services/Intents/SiriMediaInteractionDonor.swift"
AI_RELAY_FILE = "Primuse/Services/AI/PrimuseAIRelayClient.swift"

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
    {
        "name": "个人构建读 Siri 授权状态返回 restricted，不去问 INPreferences",
        "file": SIRI_FILE,
        "old": """    static var status: INSiriAuthorizationStatus {
        #if targetEnvironment(simulator)
        .restricted
        #else
        INPreferences.siriAuthorizationStatus()
        #endif
    }""",
        "new": """    static var status: INSiriAuthorizationStatus {
        #if targetEnvironment(simulator)
        .restricted
        #elseif PRIMUSE_PERSONAL_BUILD
        // 侧载包的 profile 里没有 com.apple.developer.siri，而
        // INPreferences 一进来就 assertThisProcessHasSiriEntitlement，
        // 抛 ObjC 异常、Swift 接不住，启动链当场 abort（SIGABRT）。
        // 个人构建一律按「受限」处理，Siri 词表与授权请求自然全部跳过。
        .restricted
        #else
        INPreferences.siriAuthorizationStatus()
        #endif
    }""",
        "marker": "assertThisProcessHasSiriEntitlement",
        "why": "缺 Siri entitlement 时 INPreferences 直接抛异常，没有可捕获的 Swift 路径。",
    },
    {
        "name": "个人构建请求 Siri 授权直接回调 restricted",
        "file": SIRI_FILE,
        "old": """    static func request(_ completion: @escaping (INSiriAuthorizationStatus) -> Void) {
        #if targetEnvironment(simulator)
        completion(.restricted)
        #else
        INPreferences.requestSiriAuthorization(completion)
        #endif
    }""",
        "new": """    static func request(_ completion: @escaping (INSiriAuthorizationStatus) -> Void) {
        #if targetEnvironment(simulator)
        completion(.restricted)
        #elseif PRIMUSE_PERSONAL_BUILD
        // requestSiriAuthorization 走的是同一套 entitlement 断言，同样会 abort。
        completion(.restricted)
        #else
        INPreferences.requestSiriAuthorization(completion)
        #endif
    }""",
        "marker": "requestSiriAuthorization 走的是同一套 entitlement 断言",
        "why": "同上，请求授权也必须挡掉。",
    },
    {
        "name": "个人构建判 App Attest 不可用，避免去问 DCAppAttestService",
        "file": AI_RELAY_FILE,
        "old": """    private nonisolated static let isAppAttestSupported = DCAppAttestService.shared.isSupported""",
        "new": """    #if PRIMUSE_PERSONAL_BUILD
    // 免费账号的 profile 不含 com.apple.developer.devicecheck.appattest-environment，
    // 侧载包里 App Attest 永远签不出凭证。直接判不支持，省掉一次系统服务往返。
    private nonisolated static let isAppAttestSupported = false
    #else
    private nonisolated static let isAppAttestSupported = DCAppAttestService.shared.isSupported
    #endif""",
        "marker": "appattest-environment",
        "why": "免费签名拿不到 App Attest entitlement，AI 中转功能降级为不可用即可。",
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
