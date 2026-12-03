#!/usr/bin/env python3
"""把上游 project.yml 转成"个人签名"可安装的构建规格。

免费 Apple ID（Personal Team）拿不到 iCloud/CloudKit、APNs、CarPlay、
DeviceCheck Attest、Siri、组播网络这些能力，带这些 entitlement 的包
既签不出来，强签也会在启动时崩。所以个人构建不是"原样编译"，而是先
按下面的规则裁一遍工程，再交给 xcodebuild。

做四件事：
1. 删掉免费账号签不了 / 个人用不上的 target（Watch、Mac、tvOS、小组件、
   按需资源下载扩展、测试）。
2. 从 iOS 主 target 的依赖里摘掉这些 target 的 embed。
3. 清掉 CarPlay 场景声明与 BackgroundAssets 配置。
4. 换上极简 entitlement（空字典）、清空 DEVELOPMENT_TEAM、改 bundle id。

用法：
    python3 prepare_personal_build.py --project project.yml \
        --bundle-id com.yourname.primuse --output project.personal.yml
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import yaml

APP_NAME = "Primuse"

# 只保留 iOS 主 App 与它依赖的 PrimuseKit 框架。
DROP_TARGETS = (
    "PrimuseMac",
    "PrimuseTV",
    "PrimuseTVTests",
    "PrimuseTopShelf",
    "PrimuseWatchApp",
    "PrimuseWatchWidgets",
    "PrimuseWidgetExtension",
    "PrimuseKaraokeModelDownloader",
    "PrimuseTests",
    "PrimuseMacTests",
    "CarPlayEditorUITests",
)

# BackgroundAssets（卡拉OK AI 模型按需下载）相关 Info.plist 键，
# 下载扩展被删之后这些声明只会让系统去找一个不存在的扩展。
BACKGROUND_ASSETS_KEYS = (
    "BAAppGroupID",
    "BAHasManagedAssetPacks",
    "BAUsesAppleHosting",
)

CARPLAY_SCENE_ROLE = "CPTemplateApplicationSceneSessionRoleApplication"

EMPTY_ENTITLEMENTS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict/>
</plist>
"""


def drop_embedded_targets(target: dict, dropped: set[str]) -> None:
    """从 dependencies 里摘掉指向已删除 target 的条目。"""
    deps = target.get("dependencies")
    if not deps:
        return
    kept = [
        dep
        for dep in deps
        if not (isinstance(dep, dict) and dep.get("target") in dropped)
    ]
    if kept:
        target["dependencies"] = kept
    else:
        target.pop("dependencies", None)


def strip_carplay_scene(info_properties: dict) -> None:
    """去掉 CarPlay 场景；留着它系统会去找 CarPlaySceneDelegate。"""
    manifest = info_properties.get("UIApplicationSceneManifest")
    if not isinstance(manifest, dict):
        return
    configurations = manifest.get("UISceneConfigurations")
    if isinstance(configurations, dict):
        configurations.pop(CARPLAY_SCENE_ROLE, None)
        if not configurations:
            manifest.pop("UISceneConfigurations", None)
    if not manifest:
        info_properties.pop("UIApplicationSceneManifest", None)


def strip_background_assets(info_properties: dict) -> None:
    for key in BACKGROUND_ASSETS_KEYS:
        info_properties.pop(key, None)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="project.yml")
    parser.add_argument("--output", default="project.personal.yml")
    parser.add_argument("--bundle-id", default="com.example.primuse")
    parser.add_argument(
        "--entitlements",
        default="Config/PrimusePersonal.entitlements",
        help="生成的极简 entitlement 文件路径",
    )
    args = parser.parse_args()

    source = pathlib.Path(args.project)
    if not source.exists():
        print(f"找不到 {source}", file=sys.stderr)
        return 1

    spec = yaml.safe_load(source.read_text(encoding="utf-8"))
    targets = spec.get("targets") or {}
    if APP_NAME not in targets:
        print(f"{args.project} 里没有 {APP_NAME} target", file=sys.stderr)
        return 1

    dropped = {name for name in DROP_TARGETS if name in targets}
    for name in dropped:
        targets.pop(name)

    app = targets[APP_NAME]
    drop_embedded_targets(app, dropped)

    info = app.setdefault("info", {})
    properties = info.setdefault("properties", {})
    strip_carplay_scene(properties)
    strip_background_assets(properties)

    settings = app.setdefault("settings", {}).setdefault("base", {})
    settings["PRODUCT_BUNDLE_IDENTIFIER"] = args.bundle_id
    settings["CODE_SIGN_ENTITLEMENTS"] = args.entitlements
    # 个人构建专用编译开关：源码里据此跳过 iCloud 等受限能力。
    # 正式包不带这个宏，行为不受影响。
    settings["SWIFT_ACTIVE_COMPILATION_CONDITIONS"] = "$(inherited) PRIMUSE_PERSONAL_BUILD"
    # 云构建只产出未签名包，签名和描述文件由本机工具（Sideloadly 等）负责。
    settings.pop("CODE_SIGN_STYLE", None)

    root_settings = spec.setdefault("settings", {}).setdefault("base", {})
    root_settings.pop("DEVELOPMENT_TEAM", None)
    root_settings["CODE_SIGN_STYLE"] = "Manual"

    schemes = spec.get("schemes") or {}
    for name in list(schemes):
        if name != APP_NAME:
            schemes.pop(name)
    scheme = schemes.setdefault(APP_NAME, {})
    build_targets = scheme.setdefault("build", {}).setdefault("targets", {})
    for name in list(build_targets):
        if name in dropped:
            build_targets.pop(name)

    # 测试 target 被删掉之后，scheme 里的 test 段落还指着它会生成失败。
    test = scheme.get("test")
    if isinstance(test, dict):
        kept_tests = [t for t in (test.get("targets") or []) if t not in dropped]
        if kept_tests:
            test["targets"] = kept_tests
        else:
            scheme.pop("test", None)

    entitlements_path = pathlib.Path(args.entitlements)
    entitlements_path.parent.mkdir(parents=True, exist_ok=True)
    entitlements_path.write_text(EMPTY_ENTITLEMENTS, encoding="utf-8")

    output = pathlib.Path(args.output)
    output.write_text(
        yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, width=4096),
        encoding="utf-8",
    )

    print(f"已删除 target: {', '.join(sorted(dropped)) or '无'}")
    print(f"bundle id: {args.bundle_id}")
    print(f"entitlement: {entitlements_path}")
    print(f"输出: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
