from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import NoReturn, Optional, TypedDict

import yaml

# ----------------------------------------------------------------------------
# Types
# ----------------------------------------------------------------------------


# Build OS
class BuildOS(str, Enum):
    ANDROID = "android"
    IOS = "ios"
    LINUX = "linux"
    MACOS = "macos"
    WINDOWS = "windows"

    def __str__(self):
        return self.value


# Build arch
class BuildArch(str, Enum):
    AARCH64 = "aarch64"
    AMD64 = "amd64"
    ARM64 = "arm64"
    ARM64_V8A = "arm64-v8a"
    ARMEABI_V7A = "armeabi-v7a"
    SIMULATOR_AMD64 = "simulator-amd64"
    SIMULATOR_ARM64 = "simulator-arm64"
    X64 = "x64"
    X86 = "x86"
    X86_64 = "x86_64"

    def __str__(self):
        return self.value


# Build target
class BuildTarget(str, Enum):
    ANDROID_ARM64_V8A = f"{BuildOS.ANDROID}-{BuildArch.ARM64_V8A}"
    ANDROID_ARMEABI_V7A = f"{BuildOS.ANDROID}-{BuildArch.ARMEABI_V7A}"
    ANDROID_X86 = f"{BuildOS.ANDROID}-{BuildArch.X86}"
    ANDROID_X86_64 = f"{BuildOS.ANDROID}-{BuildArch.X86_64}"
    IOS_ARM64 = f"{BuildOS.IOS}-{BuildArch.ARM64}"
    IOS_SIMULATOR_AMD64 = f"{BuildOS.IOS}-{BuildArch.SIMULATOR_AMD64}"
    IOS_SIMULATOR_ARM64 = f"{BuildOS.IOS}-{BuildArch.SIMULATOR_ARM64}"
    LINUX_AARCH64 = f"{BuildOS.LINUX}-{BuildArch.AARCH64}"
    LINUX_X86_64 = f"{BuildOS.LINUX}-{BuildArch.X86_64}"
    MACOS_AMD64 = f"{BuildOS.MACOS}-{BuildArch.AMD64}"
    MACOS_ARM64 = f"{BuildOS.MACOS}-{BuildArch.ARM64}"
    WINDOWS_ARM64 = f"{BuildOS.WINDOWS}-{BuildArch.ARM64}"
    WINDOWS_X64 = f"{BuildOS.WINDOWS}-{BuildArch.X64}"

    def __str__(self):
        return self.value

    # Build OS
    @property
    def build_os(self) -> BuildOS:
        return BuildOS(self.value.split("-", 1)[0])

    # Build arch
    @property
    def build_arch(self) -> BuildArch:
        return BuildArch(self.value.split("-", 1)[1])


# Build variant
class BuildVariant(str, Enum):
    AUDIO = "audio"
    VIDEO = "video"

    def __str__(self):
        return self.value


# Build tool
class BuildTool(str, Enum):
    CMAKE = "cmake"
    CONFIGURE = "configure"
    MESON = "meson"
    PREBUILT = "prebuilt"
    SOURCE = "source"

    def __str__(self):
        return self.value


# Build env
class BuildEnvCommon(TypedDict):
    BINDIR: str
    CC: str
    CXX: str
    AR: str
    NM: str
    STRIP: str
    CFLAGS: str
    CXXFLAGS: str
    LDFLAGS: str
    PKG_CONFIG_LIBDIR: str
    PKG_CONFIG_PATH: str

# Build env
class BuildEnv(BuildEnvCommon, total=False):
    # Darwin
    OBJC: str
    OBJCFLAGS: str
    SDKROOT: str
    MACOS_SDK: str
    DSYMUTIL: str
    # Windows
    DLLTOOL: str
    RANLIB: str
    WINDRES: str
    TRIPLE: str
    # Android; iOS; Linux; macOS; Windows
    AS: str
    # Android; Linux; Windows
    OBJCOPY: str


# Dependency
@dataclass
class Dependency:
    name: str
    version: str
    url: str
    sha256: str
    tool: BuildTool
    dependencies: list[str]
    os: Optional[list[str]] = None
    variants: Optional[list[str]] = None


# ----------------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------------

# FFmpeg configure dialect, its arch and OS names differ from ours
FFMPEG_TARGET_ARCH = {
    BuildArch.AARCH64: "aarch64",
    BuildArch.AMD64: "x86_64",
    BuildArch.ARM64: "aarch64",
    BuildArch.ARM64_V8A: "aarch64",
    BuildArch.ARMEABI_V7A: "arm",
    BuildArch.SIMULATOR_AMD64: "x86_64",
    BuildArch.SIMULATOR_ARM64: "aarch64",
    BuildArch.X64: "x86_64",
    BuildArch.X86: "x86_32",
    BuildArch.X86_64: "x86_64",
}
FFMPEG_TARGET_OS = {
    BuildOS.ANDROID: "android",
    BuildOS.IOS: "darwin",
    BuildOS.LINUX: "linux",
    BuildOS.MACOS: "darwin",
    BuildOS.WINDOWS: "mingw32",
}

# Release container per OS
RELEASE_ARCHIVE_EXT = {
    BuildOS.ANDROID: "jar",
    BuildOS.IOS: "zip",
    BuildOS.LINUX: "zip",
    BuildOS.MACOS: "zip",
    BuildOS.WINDOWS: "zip",
}

# Debug symbol container per OS
DEBUG_SYMBOL_ARCHIVE_EXT = {**RELEASE_ARCHIVE_EXT, BuildOS.ANDROID: "zip"}

# C++ runtime link flags per OS
CXX_RUNTIME = {
    BuildOS.ANDROID: "-Wl,-Bstatic -lstdc++ -Wl,-Bdynamic",
    BuildOS.IOS: "",
    BuildOS.LINUX: "-Wl,-Bstatic -lstdc++ -Wl,-Bdynamic",
    BuildOS.MACOS: "",
    BuildOS.WINDOWS: "-nostdlib++ -l:libc++.a -l:libunwind.a",
}


# Dependency metadata inputs
DEPENDENCIES_FILE = "sources/dependencies.yml"

# Input and output dirs
FLAGS_DIR = "flags"
LDFLAGS_DIR = "ldflags"
CROSS_DIR = "cross"
PATCHES_DIR = "patches"
DEPS_DIR = "deps"
BUILD_DIR = "build"
DIST_DIR = "dist"
TOOLCHAIN_DIR = "toolchain"
SYMBOLS_DIR = "symbols"

# File naming fragments
ALL = "all"
PREFIX = "prefix-"

# Meson native file for darwin cross builds, generated on the fly instead of
# checked in: build-machine tools must not inherit the target SDK from the
# environment, or nothing built for the build machine can run.
DARWIN_NATIVE_FILE = """\
# macOS build-machine tools for cross builds. The build env targets the
# OS SDK, so scrub it here for the helper tools that must run on macOS.

[binaries]
c = ['env', '-u', 'SDKROOT', '-u', 'CFLAGS', '-u', 'LDFLAGS', 'xcrun', '-sdk', 'macosx', 'clang']
cpp = ['env', '-u', 'SDKROOT', '-u', 'CXXFLAGS', '-u', 'LDFLAGS', 'xcrun', '-sdk', 'macosx', 'clang++']
ar = 'ar'
"""

# Host runtime
JOBS = str(os.cpu_count() or 4)


# ----------------------------------------------------------------------------
# Entry
# ----------------------------------------------------------------------------


# Runs one full build from flags to artifacts
def main() -> int:
    parser = argparse.ArgumentParser(prog="build.py")
    parser.add_argument("target", type=BuildTarget)
    parser.add_argument("variant", type=BuildVariant)
    parser.add_argument("--moltenvk", action="store_true",
                        help="Apple video with OpenGL and MoltenVK (macOS 12+, iOS 15+, GL-only simulator)")
    args = parser.parse_args()
    if args.moltenvk and (args.variant != BuildVariant.VIDEO or args.target.build_os not in (BuildOS.IOS, BuildOS.MACOS)):
        parser.error("--moltenvk requires an Apple video target")
    build_target = args.target
    build_variant = args.variant
    print(f"building {build_target} {build_variant}", flush=True)
    base = Path(__file__).resolve().parent
    check_host_compat(build_target)
    dependencies = target_dependencies(base, build_target, build_variant, args.moltenvk)
    cross_file = base / CROSS_DIR / f"{build_target}.txt"
    prefix = base / DEPS_DIR / f"{PREFIX}{build_target}"
    native_file = None
    if build_target.build_os == BuildOS.IOS or build_target.build_os == BuildOS.MACOS:
        # Meson only accepts a file path, so spill the generated content
        # to a temp file instead of the repo tree.
        handle, path = tempfile.mkstemp(prefix=f"native-{build_target}-", suffix=".txt")
        with os.fdopen(handle, "w") as file:
            file.write(DARWIN_NATIVE_FILE)
        native_file = Path(path)
    shutil.rmtree(prefix, ignore_errors=True)
    build_env = get_target_env(base, build_target, prefix, args.moltenvk)
    for dependency in dependencies:
        print(f"building {dependency.name}", flush=True)
        build_dependency(base, dependency, build_target, build_variant, cross_file, native_file, prefix, build_env, args.moltenvk)
    split_debug(prefix, build_target, build_env)
    if args.moltenvk:
        dist = base / DIST_DIR / "moltenvk"
        path = package_release_darwin(base, build_target, build_variant, prefix, dist)
        debug_path = package_debug_darwin(base, build_target, build_variant, prefix, dist)
    else:
        path = package_release(base, build_target, build_variant, prefix)
        debug_path = package_debug(base, build_target, build_variant, prefix)
    print(path)
    print(debug_path)
    return 0


# ----------------------------------------------------------------------------
# Dependencies
# ----------------------------------------------------------------------------


def target_dependencies(base: Path, target: BuildTarget, variant: BuildVariant, moltenvk: bool = False) -> list[Dependency]:
    skip = set()
    if target.build_os in (BuildOS.IOS, BuildOS.MACOS) and not (moltenvk and target in MOLTENVK_SLICES):
        skip = {"glslang", "moltenvk-ios", "moltenvk-macos"}
    return [dep for dep in get_dependencies(base, variant)
            if dep.name not in skip and (dep.os is None or target.build_os.value in dep.os)
            and (dep.variants is None or variant.value in dep.variants)]


# Gets dependencies in topological build order
def get_dependencies(base: Path, build_variant: Optional[BuildVariant] = None) -> list[Dependency]:
    entries = {}
    for item in yaml.safe_load((base / DEPENDENCIES_FILE).read_text()):
        try:
            tool = BuildTool(item["tool"])
        except ValueError:
            abort(f"unknown tool: {item['tool']} for dependency {item['name']}")
        entries[item["name"]] = Dependency(
            name=item["name"],
            version=item["version"],
            url=item["url"],
            sha256=item["sha256"],
            tool=tool,
            dependencies=item["dependencies"],
            os=item.get("os"),
            variants=item.get("variants"),
        )
    if build_variant is not None:
        # Video-only dependencies (e.g. libass, dav1d) stay out of audio
        # builds entirely; edges into them are pruned with the entry.
        dropped = {name for name, entry in entries.items() if entry.variants is not None and build_variant.value not in entry.variants}
        entries = {name: entry for name, entry in entries.items() if name not in dropped}
        for entry in entries.values():
            entry.dependencies = [edge for edge in entry.dependencies if edge not in dropped]
    for name, entry in entries.items():
        for edge in entry.dependencies:
            if edge not in entries:
                abort(f"unknown dependency: {edge} (required by {name})")
    tree = {name: entry.dependencies for name, entry in entries.items()}
    order = []
    done = set()
    # Builds each dependency after the ones it links against
    while len(order) < len(tree):
        ready = sorted(name for name, dependencies in tree.items() if name not in done and all(edge in done for edge in dependencies))
        if not ready:
            abort("dependency cycle")
        first = ready[0]
        done.add(first)
        order.append(first)
    return [entries[name] for name in order]


# Downloads and extracts the Android NDK once; returns its root
def fetch_android_ndk(base: Path) -> Path:
    release = "r30"
    root = base / TOOLCHAIN_DIR / f"android-ndk-{release}"
    if (root / "toolchains").is_dir():
        return root
    root.mkdir(parents=True, exist_ok=True)
    archive = base / TOOLCHAIN_DIR / f"android-ndk-{release}-linux.zip"
    download(f"https://dl.google.com/android/repository/{archive.name}", "753611f410d002cfcd3f3dc2ef49aad532089d3180b436c060a90bf0fcb64df2", archive)
    unarchive(archive, root)
    kids = [kid for kid in root.iterdir() if not kid.name.startswith(".")]
    if len(kids) == 1 and kids[0].is_dir():
        inner = kids[0]
        for leaf in inner.iterdir():
            shutil.move(str(leaf), str(root))
        inner.rmdir()
    archive.unlink()
    return root


# Downloads and extracts llvm-mingw once; returns its root
def fetch_llvm_mingw(base: Path) -> Path:
    release = "20261202"
    root = base / TOOLCHAIN_DIR / f"llvm-mingw-{release}"
    if (root / "bin").is_dir():
        return root
    root.mkdir(parents=True, exist_ok=True)
    archive = base / TOOLCHAIN_DIR / f"llvm-mingw-{release}-ucrt-ubuntu-22.04-x86_64.tar.xz"
    download(
        f"https://github.com/mstorsjo/llvm-mingw/releases/download/{release}/{archive.name}",
        "a6e2251b0e80035795726afe6b8f5be7c095826ff28434188ce18c4b82f0802b",
        archive,
    )
    unarchive(archive, root)
    kids = [kid for kid in root.iterdir() if not kid.name.startswith(".")]
    if len(kids) == 1 and kids[0].is_dir():
        inner = kids[0]
        for leaf in inner.iterdir():
            shutil.move(str(leaf), str(root))
        inner.rmdir()
    archive.unlink()
    return root


# Fails fast when the host cannot produce the requested target instead of
# emitting a broken or mislabeled artifact (e.g. x86_64 objects filed as
# linux-aarch64, or an obscure xcrun/toolchain traceback).
def check_host_compat(
    build_target: BuildTarget,
    host_platform: Optional[str] = None,
    host_machine: Optional[str] = None,
) -> None:
    if host_platform is None:
        host_platform = sys.platform
    if host_machine is None:
        host_machine = platform.machine()
    machine = host_machine.lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    build_os = build_target.build_os
    if build_os == BuildOS.IOS or build_os == BuildOS.MACOS:
        if host_platform != "darwin":
            abort(f"{build_target} requires a macOS host")
    elif build_os == BuildOS.WINDOWS:
        # The pinned llvm-mingw asset is a Linux build.
        if host_platform != "linux":
            abort(f"{build_target} requires a Linux host")
    elif build_os == BuildOS.ANDROID:
        # The NDK ships a linux-x86_64 prebuilt toolchain only.
        if host_platform != "linux" or machine != "x86_64":
            abort(f"{build_target} requires a Linux x86_64 host")
    else:
        if host_platform != "linux":
            abort(f"{build_target} requires a Linux host")
        want = "aarch64" if build_target == BuildTarget.LINUX_AARCH64 else "x86_64"
        if machine != want:
            abort(f"{build_target} requires a {want} host, not {host_machine}")


# ----------------------------------------------------------------------------
# Target env
# ----------------------------------------------------------------------------


# Gets the Linux pkg-config search path
def get_linux_pc_path() -> str:
    done = subprocess.run(["pkg-config", "--variable", "pc_path", "pkg-config"], capture_output=True, text=True)
    if done.returncode != 0:
        abort("pkg-config pc_path lookup failed")
    return done.stdout.strip()


# Resolves a Darwin SDK tool to its path
def darwin_xcrun(sdk: str, tool: str) -> str:
    done = subprocess.run(["xcrun", "-sdk", sdk, "-f", tool], capture_output=True, text=True)
    if done.returncode != 0:
        abort(f"xcrun lookup failed: {sdk} {tool}")
    return done.stdout.strip()


# Gets a Darwin SDK path
def darwin_sdk_path(sdk: str) -> str:
    done = subprocess.run(["xcrun", "-sdk", sdk, "--show-sdk-path"], capture_output=True, text=True)
    if done.returncode != 0:
        abort(f"sdk lookup failed: {sdk}")
    return done.stdout.strip()


# Gets build env per combo
def get_target_env(base: Path, build_target: BuildTarget, prefix: Path, moltenvk: bool = False) -> BuildEnv:
    ios_min = "15.0" if moltenvk else "14.0"
    macos_min = "12.0" if moltenvk else "10.15"
    pkgconfig = prefix / "lib" / "pkgconfig"
    if build_target == BuildTarget.ANDROID_ARM64_V8A:
        bindir = fetch_android_ndk(base) / "toolchains" / "llvm" / "prebuilt" / "linux-x86_64" / "bin"
        triple = "aarch64-linux-android21"
        return {
            "BINDIR": str(bindir),
            "CC": f"{bindir}/{triple}-clang",
            "CXX": f"{bindir}/{triple}-clang++",
            "AR": f"{bindir}/llvm-ar",
            "NM": f"{bindir}/llvm-nm",
            "STRIP": f"{bindir}/llvm-strip",
            "CFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": "-Wl,-O1,--icf=safe -Wl,-z,max-page-size=16384 -Wl,--gc-sections",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "OBJCOPY": f"{bindir}/llvm-objcopy",
        }
    elif build_target == BuildTarget.ANDROID_ARMEABI_V7A:
        bindir = fetch_android_ndk(base) / "toolchains" / "llvm" / "prebuilt" / "linux-x86_64" / "bin"
        triple = "armv7a-linux-androideabi21"
        return {
            "BINDIR": str(bindir),
            "CC": f"{bindir}/{triple}-clang",
            "CXX": f"{bindir}/{triple}-clang++",
            "AR": f"{bindir}/llvm-ar",
            "NM": f"{bindir}/llvm-nm",
            "STRIP": f"{bindir}/llvm-strip",
            "CFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": "-Wl,-O1,--icf=safe -Wl,-z,max-page-size=16384 -Wl,--gc-sections",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "OBJCOPY": f"{bindir}/llvm-objcopy",
        }
    elif build_target == BuildTarget.ANDROID_X86:
        bindir = fetch_android_ndk(base) / "toolchains" / "llvm" / "prebuilt" / "linux-x86_64" / "bin"
        triple = "i686-linux-android21"
        return {
            "BINDIR": str(bindir),
            "CC": f"{bindir}/{triple}-clang",
            "CXX": f"{bindir}/{triple}-clang++",
            "AR": f"{bindir}/llvm-ar",
            "NM": f"{bindir}/llvm-nm",
            "STRIP": f"{bindir}/llvm-strip",
            "CFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": "-Wl,-O1,--icf=safe -Wl,-z,max-page-size=16384 -Wl,--gc-sections",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "AS": "nasm",
            "OBJCOPY": f"{bindir}/llvm-objcopy",
        }
    elif build_target == BuildTarget.ANDROID_X86_64:
        bindir = fetch_android_ndk(base) / "toolchains" / "llvm" / "prebuilt" / "linux-x86_64" / "bin"
        triple = "x86_64-linux-android21"
        return {
            "BINDIR": str(bindir),
            "CC": f"{bindir}/{triple}-clang",
            "CXX": f"{bindir}/{triple}-clang++",
            "AR": f"{bindir}/llvm-ar",
            "NM": f"{bindir}/llvm-nm",
            "STRIP": f"{bindir}/llvm-strip",
            "CFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": "-Wl,-O1,--icf=safe -Wl,-z,max-page-size=16384 -Wl,--gc-sections",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "AS": "nasm",
            "OBJCOPY": f"{bindir}/llvm-objcopy",
        }
    elif build_target == BuildTarget.WINDOWS_ARM64:
        bindir = fetch_llvm_mingw(base) / "bin"
        triple = "aarch64-w64-mingw32"
        return {
            "BINDIR": str(bindir),
            "CC": f"{bindir}/{triple}-clang",
            "CXX": f"{bindir}/{triple}-clang++",
            "AR": f"{bindir}/llvm-ar",
            "NM": f"{bindir}/llvm-nm",
            "STRIP": f"{bindir}/llvm-strip",
            "CFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": "-Wl,--gc-sections",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "DLLTOOL": f"{bindir}/llvm-dlltool",
            "RANLIB": f"{bindir}/{triple}-ranlib",
            "WINDRES": f"{bindir}/{triple}-windres",
            "TRIPLE": triple,
            "OBJCOPY": f"{bindir}/llvm-objcopy",
        }
    elif build_target == BuildTarget.WINDOWS_X64:
        bindir = fetch_llvm_mingw(base) / "bin"
        triple = "x86_64-w64-mingw32"
        return {
            "BINDIR": str(bindir),
            "CC": f"{bindir}/{triple}-clang",
            "CXX": f"{bindir}/{triple}-clang++",
            "AR": f"{bindir}/llvm-ar",
            "NM": f"{bindir}/llvm-nm",
            "STRIP": f"{bindir}/llvm-strip",
            "CFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": "-Wl,--gc-sections",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "DLLTOOL": f"{bindir}/llvm-dlltool",
            "RANLIB": f"{bindir}/{triple}-ranlib",
            "WINDRES": f"{bindir}/{triple}-windres",
            "TRIPLE": triple,
            "AS": "nasm",
            "OBJCOPY": f"{bindir}/llvm-objcopy",
        }
    elif build_target == BuildTarget.LINUX_AARCH64:
        return {
            "BINDIR": "/usr/bin",
            "CC": "gcc",
            "CXX": "g++",
            "AR": "ar",
            "NM": "nm",
            "STRIP": "strip",
            "CFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": "-Wl,--gc-sections",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig) + ":" + get_linux_pc_path(),
            "OBJCOPY": "objcopy",
        }
    elif build_target == BuildTarget.LINUX_X86_64:
        return {
            "BINDIR": "/usr/bin",
            "CC": "gcc",
            "CXX": "g++",
            "AR": "ar",
            "NM": "nm",
            "STRIP": "strip",
            "CFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": "-Wl,--gc-sections",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig) + ":" + get_linux_pc_path(),
            "AS": "nasm",
            "OBJCOPY": "objcopy",
        }
    elif build_target == BuildTarget.IOS_ARM64:
        clang = darwin_xcrun("iphoneos", "clang")
        return {
            "BINDIR": str(Path(clang).parent),
            "CC": clang,
            "CXX": darwin_xcrun("iphoneos", "clang++"),
            "AR": darwin_xcrun("iphoneos", "ar"),
            "NM": darwin_xcrun("iphoneos", "nm"),
            "STRIP": darwin_xcrun("iphoneos", "strip"),
            "CFLAGS": f"-g -arch arm64 -miphoneos-version-min={ios_min} -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -arch arm64 -miphoneos-version-min={ios_min} -stdlib=libc++ -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": f"-arch arm64 -miphoneos-version-min={ios_min} -Wl,-dead_strip",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "OBJC": clang,
            "OBJCFLAGS": f"-g -arch arm64 -miphoneos-version-min={ios_min}",
            "SDKROOT": darwin_sdk_path("iphoneos"),
            "MACOS_SDK": darwin_sdk_path("iphoneos"),
            "DSYMUTIL": darwin_xcrun("iphoneos", "dsymutil"),
        }
    elif build_target == BuildTarget.IOS_SIMULATOR_AMD64:
        clang = darwin_xcrun("iphonesimulator", "clang")
        return {
            "BINDIR": str(Path(clang).parent),
            "CC": clang,
            "CXX": darwin_xcrun("iphonesimulator", "clang++"),
            "AR": darwin_xcrun("iphonesimulator", "ar"),
            "NM": darwin_xcrun("iphonesimulator", "nm"),
            "STRIP": darwin_xcrun("iphonesimulator", "strip"),
            "CFLAGS": f"-g -arch x86_64 -mios-simulator-version-min={ios_min} -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -arch x86_64 -mios-simulator-version-min={ios_min} -stdlib=libc++ -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": f"-arch x86_64 -mios-simulator-version-min={ios_min} -Wl,-dead_strip",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "OBJC": clang,
            "OBJCFLAGS": f"-g -arch x86_64 -mios-simulator-version-min={ios_min}",
            "SDKROOT": darwin_sdk_path("iphonesimulator"),
            "MACOS_SDK": darwin_sdk_path("iphonesimulator"),
            "DSYMUTIL": darwin_xcrun("iphonesimulator", "dsymutil"),
            "AS": "nasm",
        }
    elif build_target == BuildTarget.IOS_SIMULATOR_ARM64:
        clang = darwin_xcrun("iphonesimulator", "clang")
        return {
            "BINDIR": str(Path(clang).parent),
            "CC": clang,
            "CXX": darwin_xcrun("iphonesimulator", "clang++"),
            "AR": darwin_xcrun("iphonesimulator", "ar"),
            "NM": darwin_xcrun("iphonesimulator", "nm"),
            "STRIP": darwin_xcrun("iphonesimulator", "strip"),
            "CFLAGS": f"-g -arch arm64 -mios-simulator-version-min={ios_min} -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -arch arm64 -mios-simulator-version-min={ios_min} -stdlib=libc++ -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": f"-arch arm64 -mios-simulator-version-min={ios_min} -Wl,-dead_strip",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "OBJC": clang,
            "OBJCFLAGS": f"-g -arch arm64 -mios-simulator-version-min={ios_min}",
            "SDKROOT": darwin_sdk_path("iphonesimulator"),
            "MACOS_SDK": darwin_sdk_path("iphonesimulator"),
            "DSYMUTIL": darwin_xcrun("iphonesimulator", "dsymutil"),
        }
    elif build_target == BuildTarget.MACOS_AMD64:
        clang = darwin_xcrun("macosx", "clang")
        return {
            "BINDIR": str(Path(clang).parent),
            "CC": clang,
            "CXX": darwin_xcrun("macosx", "clang++"),
            "AR": darwin_xcrun("macosx", "ar"),
            "NM": darwin_xcrun("macosx", "nm"),
            "STRIP": darwin_xcrun("macosx", "strip"),
            "CFLAGS": f"-g -arch x86_64 -mmacosx-version-min={macos_min} -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -arch x86_64 -mmacosx-version-min={macos_min} -stdlib=libc++ -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": f"-arch x86_64 -mmacosx-version-min={macos_min} -Wl,-dead_strip",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "OBJC": clang,
            "OBJCFLAGS": f"-g -arch x86_64 -mmacosx-version-min={macos_min}",
            "SDKROOT": darwin_sdk_path("macosx"),
            "MACOS_SDK": darwin_sdk_path("macosx"),
            "DSYMUTIL": darwin_xcrun("macosx", "dsymutil"),
            "AS": "nasm",
        }
    elif build_target == BuildTarget.MACOS_ARM64:
        clang = darwin_xcrun("macosx", "clang")
        return {
            "BINDIR": str(Path(clang).parent),
            "CC": clang,
            "CXX": darwin_xcrun("macosx", "clang++"),
            "AR": darwin_xcrun("macosx", "ar"),
            "NM": darwin_xcrun("macosx", "nm"),
            "STRIP": darwin_xcrun("macosx", "strip"),
            "CFLAGS": f"-g -arch arm64 -mmacosx-version-min={macos_min} -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "CXXFLAGS": f"-g -arch arm64 -mmacosx-version-min={macos_min} -stdlib=libc++ -fPIC -I{prefix}/include -O3 -ffunction-sections -fdata-sections",
            "LDFLAGS": f"-arch arm64 -mmacosx-version-min={macos_min} -Wl,-dead_strip",
            "PKG_CONFIG_LIBDIR": str(pkgconfig),
            "PKG_CONFIG_PATH": str(pkgconfig),
            "OBJC": clang,
            "OBJCFLAGS": f"-g -arch arm64 -mmacosx-version-min={macos_min}",
            "SDKROOT": darwin_sdk_path("macosx"),
            "MACOS_SDK": darwin_sdk_path("macosx"),
            "DSYMUTIL": darwin_xcrun("macosx", "dsymutil"),
        }


# ----------------------------------------------------------------------------
# Flags and patches
# ----------------------------------------------------------------------------


# Lists flag and patch layer names from generic to specific
def layers(name: str, build_target: BuildTarget, build_variant: BuildVariant) -> list[str]:
    return [
        f"{ALL}-{name}",
        f"{build_variant}-{name}",
        f"{ALL}-{name}-{build_target.build_os}",
        f"{build_variant}-{name}-{build_target.build_os}",
        f"{ALL}-{name}-{build_target.build_os}-{build_target.build_arch}",
        f"{build_variant}-{name}-{build_target.build_os}-{build_target.build_arch}",
    ]


# Gets patch files matching variant, name, os, and arch
def get_patch_files(base: Path, name: str, build_target: BuildTarget, build_variant: BuildVariant) -> list[Path]:
    out = []
    # Generic layers first so specific layers win, mirroring get_flags.
    for layer in layers(name, build_target, build_variant):
        top = base / PATCHES_DIR / layer
        if top.is_dir():
            out += sorted(top.iterdir())
    return out


# Gets concatenated flag layers for a dependency
def get_flags(base: Path, name: str, build_target: BuildTarget, build_variant: BuildVariant, moltenvk: bool = False) -> list[str]:
    seen = {}
    lines = []
    flag_layers = layers(name, build_target, build_variant)
    if build_variant == BuildVariant.VIDEO and build_target.build_os in (BuildOS.IOS, BuildOS.MACOS):
        profile = "moltenvk" if moltenvk and build_target in MOLTENVK_SLICES else "opengl"
        flag_layers.append(f"video-{name}-darwin-{profile}")
    for layer in flag_layers:
        path = base / FLAGS_DIR / layer
        if not path.is_file():
            continue
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line in seen:
                abort(f"duplicate flag: {line} in {seen[line]} and {path}")
            seen[line] = path
            lines.append(line)
    return lines


# Gets concatenated link layers for a dependency
def get_ldflags(base: Path, name: str, build_target: BuildTarget, build_variant: BuildVariant) -> list[str]:
    seen = {}
    lines = []
    for layer in layers(name, build_target, build_variant):
        path = base / LDFLAGS_DIR / layer
        if not path.is_file():
            continue
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line in seen:
                abort(f"duplicate link flag: {line} in {seen[line]} and {path}")
            seen[line] = path
            lines.append(line)
    return lines


# ----------------------------------------------------------------------------
# Builders
# ----------------------------------------------------------------------------


# Fetches, patches, and builds one dependency
def build_dependency(base: Path, dependency: Dependency, build_target: BuildTarget, build_variant: BuildVariant, cross_file: Path, native_file: Optional[Path], prefix: Path, build_env: BuildEnv, moltenvk: bool = False) -> None:
    src = fetch_dependency(base, dependency.name, dependency.url, dependency.sha256)
    for path in get_patch_files(base, dependency.name, build_target, build_variant):
        print(f"applying {path}", flush=True)
        run(["patch", "-p1", "-i", str(path)], src)
    if dependency.tool == BuildTool.SOURCE:
        return
    flags = get_flags(base, dependency.name, build_target, build_variant, moltenvk)
    # Upstream opt-out: float formatting without std::to_chars (missing at runtime on old iOS).
    build_env = {**build_env, "CXXFLAGS": f"{build_env['CXXFLAGS']} -DHAS_STD_TO_CHARS_FP=0"}
    # Only mpv symbols stay public; support libraries build hidden.
    if dependency.name != "mpv":
        build_env = {**build_env, "CFLAGS": build_env["CFLAGS"] + " -fvisibility=hidden", "CXXFLAGS": build_env["CXXFLAGS"] + " -fvisibility=hidden"}
    link = get_ldflags(base, dependency.name, build_target, build_variant)
    if link:
        build_env = {**build_env, "LDFLAGS": f"{build_env['LDFLAGS']} -L{prefix / 'lib'} {CXX_RUNTIME[build_target.build_os]} {' '.join(link)}".strip()}
    elif build_variant == BuildVariant.VIDEO:
        # Meson link-tests (e.g. libplacebo's glslang lookup) search the link
        # path, not the pkg-config path; keep it hermetic for video builds.
        build_env = {**build_env, "LDFLAGS": f"{build_env['LDFLAGS']} -L{prefix / 'lib'}"}
    if dependency.name == "ffmpeg":
        build_ffmpeg(src, build_target, prefix, flags, build_env)
    elif (
        dependency.name == "libplacebo"
        and build_variant == BuildVariant.VIDEO
        and (build_target.build_os not in (BuildOS.IOS, BuildOS.MACOS) or "-Dvulkan=enabled" in flags)
    ):
        # Meson finds libraries only in its search dirs, not the prefix link
        # path; point its glslang lookup (static libs, no pkg-config) there.
        build_meson(src, prefix, cross_file, native_file, [*flags, f"-Dvulkan-sdk={prefix}"], build_env)
    elif dependency.name == "shaderc":
        # Build the combined archive so loading libmpv requires no shader compiler DLL.
        flags.append(f"-DSHADERC_THIRD_PARTY_ROOT_DIR={src.parent}")
        build_cmake(src, build_target, prefix, flags, build_env, ["shaderc_combined", "shaderc_combined-pkg-config"])
        shutil.copytree(src / "libshaderc" / "include", prefix / "include", dirs_exist_ok=True)
        shutil.copy(src / BUILD_DIR / "libshaderc" / "libshaderc_combined.a", prefix / "lib")
        shutil.copy(src / BUILD_DIR / "shaderc_combined.pc", prefix / "lib" / "pkgconfig" / "shaderc.pc")
    elif dependency.tool == BuildTool.PREBUILT:
        build_prebuilt(base, dependency, src, build_target, prefix)
    elif dependency.tool == BuildTool.MESON:
        build_meson(src, prefix, cross_file, native_file, flags, build_env)
    elif dependency.tool == BuildTool.CMAKE:
        build_cmake(src, build_target, prefix, flags, build_env)
    else:
        build_configure(src, prefix, flags, build_env)


# Fetches the hash-pinned source into a fresh dir
def fetch_dependency(base: Path, name: str, url: str, sha: str) -> Path:
    dest = base / DEPS_DIR / name
    (base / DEPS_DIR).mkdir(parents=True, exist_ok=True)
    # Several Vulkan SDK components share the same archive filename.
    archive = base / DEPS_DIR / f"{name}-{url.rsplit('/', 1)[-1]}"
    download(url, sha, archive)
    unarchive(archive, dest)
    flatten_single_top(dest)
    return dest


# Collapses a single top-level directory, laying its leaves in dest
def flatten_single_top(dest: Path) -> None:
    kids = list(dest.iterdir())
    if len(kids) == 1 and kids[0].is_dir():
        inner = kids[0]
        # Stage through a sibling directory: moving the inner tree's leaves
        # straight into dest breaks when one shares the inner name itself
        # (e.g. MoltenVK/MoltenVK), colliding with the directory moved from.
        staging = dest.parent / f"{dest.name}.flattened"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir()
        for leaf in inner.iterdir():
            shutil.move(str(leaf), str(staging))
        shutil.rmtree(dest)
        staging.rename(dest)


def verify_videotoolbox(src: Path, args: list[str]) -> None:
    config = (src / "config_components.h").read_text()
    enabled = set(re.findall(r"^#define CONFIG_(\w+)_HWACCEL 1$", config, re.MULTILINE))
    requested = [
        arg.removeprefix("--enable-hwaccel=") for arg in args
        if arg.startswith("--enable-hwaccel=") and arg.endswith("_videotoolbox")
    ]
    missing = [name for name in requested if name.upper() not in enabled]
    if missing:
        abort(f"FFmpeg disabled requested VideoToolbox accelerators: {', '.join(missing)}")


# Cross compiles and installs with FFmpeg configure
def build_ffmpeg(src: Path, build_target: BuildTarget, prefix: Path, args: list[str], build_env: BuildEnv) -> None:
    if build_target.build_os == BuildOS.IOS or build_target.build_os == BuildOS.MACOS:
        # Builds host tools against the macOS SDK; the target SDKROOT makes them un-runnable
        sysroot = darwin_sdk_path("macosx")
        host = [
            "--host-cc=cc",
            f"--host-cflags=-g -isysroot {sysroot}",
            f"--host-ldflags=-isysroot {sysroot}",
        ]
    else:
        host = []
    try:
        run(
            [
                "./configure",
                f"--prefix={prefix}",
                "--enable-cross-compile",
                f"--extra-cflags=-I{prefix / 'include'}",
                f"--extra-ldflags=-L{prefix / 'lib'}",
                f"--target-os={FFMPEG_TARGET_OS[build_target.build_os]}",
                f"--arch={FFMPEG_TARGET_ARCH[build_target.build_arch]}",
                f"--cc={build_env['CC']}",
                f"--cxx={build_env['CXX']}",
                f"--ar={build_env['AR']}",
                f"--nm={build_env['NM']}",
                f"--strip={build_env['STRIP']}",
                "--pkg-config=pkg-config",
            ]
            + host
            + args,
            src,
            build_env,
        )
    except SystemExit:
        print("\n".join((src / "ffbuild" / "config.log").read_text().splitlines()[-40:]), flush=True)
        raise
    if build_target.build_os in (BuildOS.IOS, BuildOS.MACOS) and "--enable-videotoolbox" in args:
        # FFmpeg can silently drop a requested accelerator when a dependency is absent.
        verify_videotoolbox(src, args)
    if build_target.build_os == BuildOS.WINDOWS:
        # Configure leaves dlltool and windres untargeted; point them at the toolchain
        mak = src / "ffbuild" / "config.mak"
        lines = []
        for line in mak.read_text().splitlines():
            if line.startswith("DLLTOOL="):
                line = f"DLLTOOL={build_env['DLLTOOL']}"
            if line.startswith("WINDRES="):
                line = f"WINDRES={build_env['WINDRES']} --target={build_env['TRIPLE']}"
            lines.append(line)
        mak.write_text("\n".join(lines) + "\n")
    run(["make", f"-j{JOBS}"], src, build_env)
    run(["make", "install"], src, build_env)


# MoltenVK static slice per Apple target; simulator slices ship no Vulkan
MOLTENVK_SLICES = {
    BuildTarget.MACOS_AMD64: "macos-arm64_x86_64",
    BuildTarget.MACOS_ARM64: "macos-arm64_x86_64",
    BuildTarget.IOS_ARM64: "ios-arm64",
}


# Installs a prebuilt upstream binary package (MoltenVK): no compilation,
# just the static library for the target plus the vulkan pkg-config file
# mpv and libplacebo look up. Headers come from the vendored Vulkan-Headers.
def build_prebuilt(base: Path, dependency: Dependency, src: Path, build_target: BuildTarget, prefix: Path) -> None:
    if dependency.name in ("moltenvk-ios", "moltenvk-macos"):
        build_moltenvk(base, src, build_target, prefix)
    else:
        abort(f"no prebuilt installer: {dependency.name}")


# Installs the MoltenVK static library matching the target
def build_moltenvk(base: Path, src: Path, build_target: BuildTarget, prefix: Path) -> None:
    if build_target not in MOLTENVK_SLICES:
        # Simulator slices have no MoltenVK slice and no vulkan flags.
        print(f"skipping moltenvk for {build_target}", flush=True)
        return
    # The tarball nests MoltenVK/MoltenVK, which the generic flattener leaves
    # in place; locate the slice by name instead of assuming a layout.
    original = next(leaf for leaf in src.rglob("libMoltenVK.a") if leaf.parent.name == MOLTENVK_SLICES[build_target])
    (prefix / "lib").mkdir(parents=True, exist_ok=True)
    shutil.copy(original, prefix / "lib" / "libMoltenVK.a")
    frameworks = "Metal Foundation QuartzCore CoreGraphics IOSurface"
    frameworks += " IOKit AppKit" if build_target.build_os == BuildOS.MACOS else " UIKit"
    framework_flags = " ".join(f"-framework {name}" for name in frameworks.split())
    headers = next(entry.version for entry in get_dependencies(base) if entry.name == "vulkan-headers")
    (prefix / "lib" / "pkgconfig").mkdir(parents=True, exist_ok=True)
    (prefix / "lib" / "pkgconfig" / "vulkan.pc").write_text(
        f"""\
prefix={prefix}
libdir=${{prefix}}/lib
includedir=${{prefix}}/include

Name: vulkan
Description: Vulkan headers with the MoltenVK implementation
Version: {headers}
Libs: -L${{libdir}} -lMoltenVK -lc++ {framework_flags}
Cflags: -I${{includedir}}
"""
    )


# Builds and installs with meson
def build_meson(src: Path, prefix: Path, cross_file: Path, native_file: Optional[Path], args: list[str], build_env: BuildEnv) -> None:
    builddir = src / BUILD_DIR
    shutil.rmtree(builddir, ignore_errors=True)
    # A native file gives cross builds a working build-machine compiler for
    # helper tools (e.g. fribidi codegen); targets without one are unaffected.
    native_args = [f"--native-file={native_file}"] if native_file is not None else []
    run(
        ["meson", "setup", str(builddir), str(src), f"--prefix={prefix}", f"--cross-file={cross_file}"] + native_args + args,
        src,
        build_env,
    )
    run(["meson", "compile", "-C", str(builddir)], src, build_env)
    run(["meson", "install", "-C", str(builddir)], src, build_env)


# Builds and installs with cmake
def build_cmake(src: Path, build_target: BuildTarget, prefix: Path, args: list[str], build_env: BuildEnv, targets: Optional[list[str]] = None) -> None:
    builddir = src / BUILD_DIR
    shutil.rmtree(builddir, ignore_errors=True)
    builddir.mkdir()
    cmake_args = [
        "cmake",
        f"-DCMAKE_INSTALL_PREFIX={prefix}",
        f"-DCMAKE_C_COMPILER={build_env['CC']}",
        f"-DCMAKE_CXX_COMPILER={build_env['CXX']}",
        # Never try to execute target binaries during feature checks.
        "-DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY",
    ]
    if build_target.build_os == BuildOS.WINDOWS:
        processor = "ARM64" if build_target.build_arch == BuildArch.ARM64 else "AMD64"
        cmake_args += [
            "-DCMAKE_SYSTEM_NAME=Windows",
            f"-DCMAKE_SYSTEM_PROCESSOR={processor}",
        ]
    # Lets vendored cmake packages find each other (e.g. the vulkan loader
    # needs the Vulkan-Headers config); harmless for self-contained deps.
    run(
        cmake_args + args + [str(src)],
        builddir,
        {**build_env, "CMAKE_PREFIX_PATH": str(prefix)},
    )
    if targets:
        run(["cmake", "--build", ".", "--parallel", JOBS, "--target", *targets], builddir, build_env)
        return
    run(["cmake", "--build", ".", "--parallel", JOBS], builddir, build_env)
    run(["cmake", "--install", "."], builddir, build_env)


# Builds and installs with configure
def build_configure(src: Path, prefix: Path, args: list[str], build_env: BuildEnv) -> None:
    run(["./configure", f"--prefix={prefix}"] + args, src, build_env)
    run(["make", f"-j{JOBS}"], src, build_env)
    run(["make", "install"], src, build_env)


# ----------------------------------------------------------------------------
# Debug symbols
# ----------------------------------------------------------------------------


# Moves debug info to sidecars
def split_debug(prefix: Path, build_target: BuildTarget, build_env: BuildEnv) -> None:
    symbols = prefix / SYMBOLS_DIR
    symbols.mkdir(exist_ok=True)
    if build_target.build_os == BuildOS.IOS or build_target.build_os == BuildOS.MACOS:
        leaves = [leaf for leaf in (prefix / "lib").iterdir() if leaf.is_file() and not leaf.is_symlink() and leaf.suffix != ".a"]
        for leaf in sorted(leaves):
            bundle = symbols / f"{leaf.name}.dSYM"
            run(build_env["DSYMUTIL"].split() + [str(leaf), "-o", str(bundle)], prefix)
            run(build_env["STRIP"].split() + ["-S", str(leaf)], prefix)
    elif build_target.build_os == BuildOS.WINDOWS:
        leaves = [leaf for leaf in (prefix / "lib").iterdir() if leaf.is_file() and not leaf.is_symlink() and leaf.suffix == ".dll"]
        bindir = prefix / "bin"
        if bindir.is_dir():
            leaves += [leaf for leaf in bindir.iterdir() if leaf.is_file() and not leaf.is_symlink() and leaf.suffix in (".dll", ".exe")]
        for leaf in sorted(leaves):
            debug = symbols / f"{leaf.name}.debug"
            run(build_env["OBJCOPY"].split() + ["--only-keep-debug", str(leaf), str(debug)], prefix)
            run(build_env["STRIP"].split() + [str(leaf)], prefix)
            run(build_env["OBJCOPY"].split() + [f"--add-gnu-debuglink={debug.name}", str(leaf)], symbols)
    else:
        leaves = [leaf for leaf in (prefix / "lib").iterdir() if leaf.is_file() and not leaf.is_symlink() and leaf.suffix != ".a"]
        for leaf in sorted(leaves):
            debug = symbols / f"{leaf.name}.debug"
            run(build_env["OBJCOPY"].split() + ["--only-keep-debug", str(leaf), str(debug)], prefix)
            run(build_env["STRIP"].split() + [str(leaf)], prefix)
            run(build_env["OBJCOPY"].split() + [f"--add-gnu-debuglink={debug.name}", str(leaf)], symbols)


# Assembles debug symbols and static archives under one dir
def assemble_debug_symbols(prefix: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for leaf in sorted((prefix / SYMBOLS_DIR).iterdir()):
        if leaf.is_dir():
            shutil.copytree(leaf, dest / leaf.name)
        else:
            shutil.copy2(leaf, dest / leaf.name)
    for leaf in sorted((prefix / "lib").glob("*.a")):
        shutil.copy2(leaf, dest / leaf.name)


# ----------------------------------------------------------------------------
# Packaging
# ----------------------------------------------------------------------------


# Packages the release artifact for one target
def package_release(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path) -> Path:
    if build_target.build_os == BuildOS.IOS or build_target.build_os == BuildOS.MACOS:
        return package_release_darwin(base, build_target, build_variant, prefix)
    if build_target.build_os == BuildOS.ANDROID:
        return package_release_android(base, build_target, build_variant, prefix)
    if build_target.build_os == BuildOS.WINDOWS:
        return package_release_windows(base, build_target, build_variant, prefix)
    return package_release_linux(base, build_target, build_variant, prefix)


def verify_darwin_links(otool_output: str) -> None:
    # otool -L prints the binary path, then its install name and dependencies.
    names = [line.strip().split(" (compatibility version", 1)[0]
             for line in otool_output.splitlines()[1:] if line.strip()]
    if not names or names[0] != "@rpath/Mpv.framework/Mpv":
        abort("invalid Mpv.framework install name")
    external = [name for name in names[1:] if not name.startswith(("/System/Library/", "/usr/lib/"))]
    if external:
        abort(f"Mpv.framework requires unbundled libraries: {', '.join(external)}")


# Packs *.xcframework in a zip
# Release zip:
#   Mpv.xcframework/
#     Info.plist
#     <slice>/
#       Mpv.framework/
def package_release_darwin(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path, dist: Optional[Path] = None) -> Path:
    dist = dist or base / DIST_DIR
    dist.mkdir(parents=True, exist_ok=True)
    stem = f"libmpv_{build_target.build_os}_{build_target.build_arch}_{build_variant}"
    version = next(d.version for d in get_dependencies(base) if d.name == "mpv")
    work = base / DEPS_DIR / f"framework-{build_target}"
    shutil.rmtree(work, ignore_errors=True)
    vers = work / "Mpv.framework" / "Versions" / "A"
    (vers / "Headers").mkdir(parents=True)
    (vers / "Modules").mkdir(parents=True)
    (vers / "Resources").mkdir(parents=True)
    dylibs = sorted(leaf for leaf in (prefix / "lib").iterdir() if leaf.suffix == ".dylib" and not leaf.is_symlink())
    if len(dylibs) != 1:
        abort(f"expected one dylib in {prefix / 'lib'}")
    shutil.copy(dylibs[0], vers / "Mpv")
    run(["install_name_tool", "-id", "@rpath/Mpv.framework/Mpv", str(vers / "Mpv")], base)
    # The app embeds only Mpv.framework. Reject accidental links to the build host.
    linked = subprocess.check_output(["otool", "-L", str(vers / "Mpv")], text=True)
    verify_darwin_links(linked)
    for leaf in sorted((prefix / "include" / "mpv").glob("*.h")):
        shutil.copy(leaf, vers / "Headers" / leaf.name)
    (vers / "Headers" / "Mpv.h").write_text(
        '#import "client.h"\n'
        '#import "render.h"\n'
        '#import "render_gl.h"\n'
        '#import "render_d3d11.h"\n'
        '#import "stream_cb.h"\n'
    )
    (vers / "Modules" / "module.modulemap").write_text('framework module Mpv {\n  umbrella header "Mpv.h"\n  export *\n  module * { export * }\n}\n')
    (vers / "Resources" / "Info.plist").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleExecutable</key>
  <string>Mpv</string>
  <key>CFBundleIdentifier</key>
  <string>io.mpv.Mpv</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Mpv</string>
  <key>CFBundlePackageType</key>
  <string>FMWK</string>
  <key>CFBundleShortVersionString</key>
  <string>{version}</string>
  <key>CFBundleVersion</key>
  <string>{version}</string>
</dict>
</plist>
""")
    framework = work / "Mpv.framework"
    if build_target.build_os == BuildOS.IOS:
        # iOS frameworks must be shallow bundles: Xcode rejects versioned
        # layouts ("expected Info.plist at the root level since the platform
        # uses shallow bundles"). Flatten Versions/A into the framework root.
        for leaf in sorted(vers.iterdir()):
            shutil.move(str(leaf), str(framework / leaf.name))
        shutil.rmtree(framework / "Versions")
        (framework / "Resources" / "Info.plist").rename(framework / "Info.plist")
        (framework / "Resources").rmdir()
    else:
        # macOS frameworks stay versioned.
        (framework / "Versions" / "Current").symlink_to("A")
        (framework / "Headers").symlink_to("Versions/Current/Headers")
        (framework / "Mpv").symlink_to("Versions/Current/Mpv")
        (framework / "Modules").symlink_to("Versions/Current/Modules")
        (framework / "Resources").symlink_to("Versions/Current/Resources")
    xcframework = work / "Mpv.xcframework"
    run(["xcodebuild", "-create-xcframework", "-framework", str(framework), "-output", str(xcframework)], base)
    path = dist / f"{stem}.{RELEASE_ARCHIVE_EXT[build_target.build_os]}"
    archive(work, path, ["Mpv.xcframework"])
    return path


# Packs release shared libraries and headers in a zip
# Release jar:
#   lib/<arch>/
#     libmpv.so
#     <needed>.so
def package_release_android(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path) -> Path:
    dist = base / DIST_DIR
    dist.mkdir(exist_ok=True)
    stem = f"libmpv_{build_target.build_os}_{build_target.build_arch}_{build_variant}"
    libs = sorted(leaf for leaf in (prefix / "lib").iterdir() if not leaf.is_dir() and leaf.suffix != ".a")
    names = {"libmpv.so"}
    for leaf in libs:
        names |= shared_lib_needed(leaf)
    libs = [leaf for leaf in libs if leaf.name in names]
    path = dist / f"{stem}.{RELEASE_ARCHIVE_EXT[build_target.build_os]}"
    src = base / DEPS_DIR / f"src-{build_target}"
    shutil.rmtree(src, ignore_errors=True)
    (src / "lib" / build_target.build_arch).mkdir(parents=True)
    for leaf in libs:
        copy_preserving_symlink(leaf, src / "lib" / build_target.build_arch)
    archive(src, path, ["lib"])
    shutil.rmtree(src, ignore_errors=True)
    return path


# Packs release shared libraries and headers in a zip
# Release zip:
#   include/mpv/*.h
#   *.dll.a
#   *.dll
def package_release_windows(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path) -> Path:
    dist = base / DIST_DIR
    dist.mkdir(exist_ok=True)
    stem = f"libmpv_{build_target.build_os}_{build_target.build_arch}_{build_variant}"
    path = dist / f"{stem}.{RELEASE_ARCHIVE_EXT[build_target.build_os]}"
    src = base / DEPS_DIR / f"src-{build_target}"
    shutil.rmtree(src, ignore_errors=True)
    (src / "include" / "mpv").mkdir(parents=True)
    for leaf in sorted((prefix / "include" / "mpv").glob("*.h")):
        shutil.copy(leaf, src / "include" / "mpv" / leaf.name)
    members = ["include"]
    for leaf in sorted((prefix / "lib").glob("*.dll.a")):
        shutil.copy(leaf, src / leaf.name)
        members.append(leaf.name)
    for leaf in sorted((prefix / "bin").glob("*.dll")):
        shutil.copy(leaf, src / leaf.name)
        members.append(leaf.name)
    archive(src, path, members)
    shutil.rmtree(src, ignore_errors=True)
    return path


# Packs release shared libraries and headers in a zip
# Release zip:
#   lib/
#     *.so*
#   include/
def package_release_linux(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path) -> Path:
    dist = base / DIST_DIR
    dist.mkdir(exist_ok=True)
    stem = f"libmpv_{build_target.build_os}_{build_target.build_arch}_{build_variant}"
    path = dist / f"{stem}.{RELEASE_ARCHIVE_EXT[build_target.build_os]}"
    src = base / DEPS_DIR / f"src-{build_target}"
    shutil.rmtree(src, ignore_errors=True)
    (src / "lib").mkdir(parents=True)
    for leaf in sorted((prefix / "lib").iterdir()):
        if not leaf.is_dir() and leaf.suffix != ".a":
            copy_preserving_symlink(leaf, src / "lib")
    shutil.copytree(prefix / "include", src / "include")
    archive(src, path, ["lib", "include"])
    shutil.rmtree(src, ignore_errors=True)
    return path


# Packages the debug symbols artifact for one target
def package_debug(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path) -> Path:
    if build_target.build_os == BuildOS.IOS or build_target.build_os == BuildOS.MACOS:
        return package_debug_darwin(base, build_target, build_variant, prefix)
    if build_target.build_os == BuildOS.ANDROID:
        return package_debug_android(base, build_target, build_variant, prefix)
    if build_target.build_os == BuildOS.WINDOWS:
        return package_debug_windows(base, build_target, build_variant, prefix)
    return package_debug_linux(base, build_target, build_variant, prefix)


# Packs debug symbols and static archives in a zip
# Debug zip:
#   lib/
#     *.dSYM/
#     *.a
def package_debug_darwin(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path, dist: Optional[Path] = None) -> Path:
    dist = dist or base / DIST_DIR
    dist.mkdir(parents=True, exist_ok=True)
    stem = f"libmpv_{build_target.build_os}_{build_target.build_arch}_{build_variant}"
    debug = dist / f"{stem}-debug.{DEBUG_SYMBOL_ARCHIVE_EXT[build_target.build_os]}"
    src = base / DEPS_DIR / f"src-{build_target}"
    shutil.rmtree(src, ignore_errors=True)
    assemble_debug_symbols(prefix, src / "lib")
    archive(src, debug, ["lib"])
    shutil.rmtree(src, ignore_errors=True)
    return debug


# Packs debug symbols and static archives in a zip
# Debug zip:
#   lib/<arch>/
#     *.debug
#     *.a
def package_debug_android(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path) -> Path:
    dist = base / DIST_DIR
    dist.mkdir(exist_ok=True)
    stem = f"libmpv_{build_target.build_os}_{build_target.build_arch}_{build_variant}"
    debug = dist / f"{stem}-debug.{DEBUG_SYMBOL_ARCHIVE_EXT[build_target.build_os]}"
    src = base / DEPS_DIR / f"src-{build_target}"
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    assemble_debug_symbols(prefix, src / "lib" / build_target.build_arch)
    archive(src, debug, ["lib"])
    shutil.rmtree(src, ignore_errors=True)
    return debug


# Packs debug symbols and static archives in a zip
# Debug zip:
#   *.debug
#   *.a
def package_debug_windows(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path) -> Path:
    dist = base / DIST_DIR
    dist.mkdir(exist_ok=True)
    stem = f"libmpv_{build_target.build_os}_{build_target.build_arch}_{build_variant}"
    debug = dist / f"{stem}-debug.{DEBUG_SYMBOL_ARCHIVE_EXT[build_target.build_os]}"
    src = base / DEPS_DIR / f"src-{build_target}"
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    assemble_debug_symbols(prefix, src)
    archive(src, debug, sorted(leaf.name for leaf in src.iterdir()))
    shutil.rmtree(src, ignore_errors=True)
    return debug


# Packs debug symbols and static archives in a zip
# Debug zip:
#   lib/
#     *.debug
#     *.a
def package_debug_linux(base: Path, build_target: BuildTarget, build_variant: BuildVariant, prefix: Path) -> Path:
    dist = base / DIST_DIR
    dist.mkdir(exist_ok=True)
    stem = f"libmpv_{build_target.build_os}_{build_target.build_arch}_{build_variant}"
    debug = dist / f"{stem}-debug.{DEBUG_SYMBOL_ARCHIVE_EXT[build_target.build_os]}"
    src = base / DEPS_DIR / f"src-{build_target}"
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    assemble_debug_symbols(prefix, src / "lib")
    archive(src, debug, ["lib"])
    shutil.rmtree(src, ignore_errors=True)
    return debug


# ----------------------------------------------------------------------------
# Files
# ----------------------------------------------------------------------------


# Downloads a file
def download(url: str, sha: str, dest: Path) -> None:
    def digest() -> Optional[str]:
        if not dest.is_file():
            return None
        result = hashlib.sha256()
        with open(dest, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                result.update(chunk)
        return result.hexdigest()

    if digest() == sha:
        return
    # A stale or corrupt cache is refetched in the same run, not fatal.
    dest.unlink(missing_ok=True)
    for attempt in (1, 2, 3):
        try:
            # Bust through poisoned egress caches: some runners received
            # stale bytes for one asset while the origin serves the pinned
            # hash everywhere else.
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "libmpv-build",
                    "Accept": "*/*",
                    "Cache-Control": "no-cache",
                },
            )
            with urllib.request.urlopen(request, timeout=120) as response, open(dest, "wb") as handle:
                shutil.copyfileobj(response, handle)
        except (OSError, ValueError):
            if attempt == 3:
                raise
        else:
            if digest() == sha:
                return
            dest.unlink(missing_ok=True)
        if attempt < 3:
            time.sleep(5 * attempt)
    abort(f"bad sha256: {dest} (want {sha}, got {digest()})")


# Archives a zip file
def archive(src: Path, dest: Path, members: list[str]) -> None:
    def visit(leaf: Path, archive_name: str) -> None:
        if leaf.is_symlink():
            info = zipfile.ZipInfo(archive_name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            bundle.writestr(info, os.readlink(leaf))
        elif leaf.is_dir():
            for kid in sorted(leaf.iterdir()):
                visit(kid, f"{archive_name}/{kid.name}")
        else:
            # Fixed timestamp so identical inputs produce identical zips.
            info = zipfile.ZipInfo(archive_name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | stat.S_IMODE(leaf.stat().st_mode)) << 16
            with open(leaf, "rb") as handle:
                bundle.writestr(info, handle.read())

    dest.unlink(missing_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as bundle:
        for member in members:
            visit(src / member, member)


# Copies one file, preserving symlinks instead of dereferencing them
def copy_preserving_symlink(leaf: Path, dest: Path) -> None:
    target = dest / leaf.name
    if leaf.is_symlink():
        if target.is_symlink() or target.exists():
            target.unlink()
        target.symlink_to(os.readlink(leaf))
    else:
        shutil.copy2(leaf, target)


# Lists the libraries a shared object resolves at load time, read from
# its DT_NEEDED entries with a string-table heuristic as fallback
def shared_lib_needed(leaf: Path) -> set[str]:
    try:
        done = subprocess.run(["readelf", "-d", str(leaf)], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        out = subprocess.run(["strings", "-a", leaf.resolve()], capture_output=True, check=True)
        text = out.stdout.decode("utf-8", "replace")
        return {token for token in text.split() if token.startswith("lib") and ".so" in token}
    text = done.stdout.decode("utf-8", "replace")
    return {match.group(1) for match in re.finditer(r"\(NEEDED\)[^[]*\[([^\]]+)\]", text)}


# Unarchives a zip or tarball file
def unarchive(src: Path, dest: Path) -> Path:
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    if zipfile.is_zipfile(src):
        with zipfile.ZipFile(src) as bundle:
            for info in bundle.infolist():
                attrs = info.external_attr >> 16
                if stat.S_ISLNK(attrs):
                    target = dest / info.filename
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.symlink_to(bundle.read(info).decode())
                else:
                    target = Path(bundle.extract(info, dest))
                    mode = stat.S_IMODE(attrs)
                    if mode:
                        target.chmod(mode)
    else:
        with tarfile.open(src) as bundle:
            # Every archive extracted here is hash-pinned to an official
            # upstream release, and some (e.g. llvm-mingw) ship symlinks
            # that only resolve once flattened below. Trust the bytes.
            try:
                bundle.extractall(dest, filter="fully_trusted")
            except TypeError:
                # Python without tarfile filters.
                bundle.extractall(dest)
    return dest


# ----------------------------------------------------------------------------
# Commandline
# ----------------------------------------------------------------------------


# Runs a command and aborts on failure
def run(cmd: list[str], cwd: Path, build_env: BuildEnv = {}) -> None:
    env = {**os.environ, **build_env}
    if build_env and "BINDIR" in build_env:
        env["PATH"] = build_env["BINDIR"] + os.pathsep + env["PATH"]
    done = subprocess.run(cmd, cwd=cwd, env=env)
    if done.returncode != 0:
        abort(f"failed in {cwd}: {' '.join(str(part) for part in cmd)}")


# Aborts with a message
def abort(message: str) -> NoReturn:
    sys.exit(message)


if __name__ == "__main__":
    sys.exit(main())
