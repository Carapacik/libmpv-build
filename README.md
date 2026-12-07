# libmpv-build

libmpv for Android, iOS, Linux, macOS & Windows.

## Requirements

System packages:

- `cmake`
- `git`
- `make`
- `nasm`
- `pkg-config`

Linux only:

- `libasound2-dev`
- `libpulse-dev`

macOS only:

- Full Xcode with the macOS and iOS SDKs and command line tools

Python packages:

- `jinja2`
- `meson`
- `ninja`
- `pyyaml`

## Build

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python build.py <target> <variant>
```

### Targets

<table>
<tr><th>Host</th><th>Target</th></tr>
<tr><td rowspan="8">Linux</td><td><code>android-arm64-v8a</code></td></tr>
<tr><td><code>android-armeabi-v7a</code></td></tr>
<tr><td><code>android-x86</code></td></tr>
<tr><td><code>android-x86_64</code></td></tr>
<tr><td><code>linux-aarch64</code></td></tr>
<tr><td><code>linux-x86_64</code></td></tr>
<tr><td><code>windows-arm64</code></td></tr>
<tr><td><code>windows-x64</code></td></tr>
<tr><td rowspan="5">macOS</td><td><code>ios-arm64</code></td></tr>
<tr><td><code>ios-simulator-amd64</code></td></tr>
<tr><td><code>ios-simulator-arm64</code></td></tr>
<tr><td><code>macos-amd64</code></td></tr>
<tr><td><code>macos-arm64</code></td></tr>
</table>

### Variants

- `video`
- `audio`

Release & debug symbol archives land in `dist/`.

### Apple video playback

The video builds include FFmpeg VideoToolbox support for H.264, HEVC, VP9,
AV1, ProRes, H.263, MPEG-1, MPEG-2 and MPEG-4. Hardware support depends on the
device, OS and stream profile. Software decoders remain available.

Each universal ZIP contains one Mpv.xcframework with its dependencies linked
statically. macOS uses CGL / OpenGL for VideoToolbox texture import. iOS
uses OpenGL ES. Both use the host application's OpenGL context.

| Apple video profile | macOS Intel / Apple Silicon | iOS | Graphics |
| --- | --- | --- | --- |
| Default | 10.15 / 11.0 | 14 | OpenGL / OpenGL ES |
| `--moltenvk` | 12 / 12 | 15 | OpenGL / OpenGL ES plus Vulkan via MoltenVK 1.4.2 on physical devices |

Build the combined profile for media_kit on macOS from the repository root
with the Python environment activated:

```sh
bash scripts/build-darwin-video.sh
```

For a single slice use `python3 build.py ios-arm64 video --moltenvk`.
Output goes to `dist/moltenvk/`. The simulator slices use OpenGL ES because
the pinned iOS archive only supplies a device library. The combined build
includes VideoToolbox interop with libplacebo via Metal textures. The
[libmpv 0.42 Render API](https://github.com/mpv-player/mpv/blob/v0.42.0/include/mpv/render.h)
does not accept a Metal or Vulkan render target. Flutter still uses OpenGL.
Migrating the texture bridge will require additional code.

For a playback check, set `hwdec=auto` before initializing mpv and play a
local H.264 or HEVC clip with real video output. Inspect `hwdec-current` and
`video-params/hw-pixelformat` during playback. Repeat with AV1 and ProRes on
supported hardware. Compare with `hwdec=no` and check seeking, colors and
frame drops. Use a physical device for iOS hardware decoding checks.
The Flutter test with `vo=null` does not exercise texture import.

## Flags

```
flags/<variant>-<dependency>[-<target>]
```

Examples:

- `flags/all-ffmpeg`: hits everything
- `flags/all-ffmpeg-windows`: hits Windows only
- `flags/audio-ffmpeg-windows-x64`: hits Windows x64 audio only

## Link flags

```
ldflags/<variant>-<dependency>[-<target>]
```

Examples:

- `ldflags/all-mpv`: static deps for every build
- `ldflags/all-mpv-windows`: Windows system libs only

## Patches

```
patches/<variant>-<dependency>[-<target>]
```

Examples:

- `patches/all-mpv/`: hits everything
- `patches/all-mpv-android/`: hits Android only
- `patches/audio-ffmpeg-android-arm64-v8a/`: hits Android arm64-v8a audio only

## Dependencies

| Dependency       | Version     |
| ---------------- | ----------- |
| `fast-float`     | `9.0.0`     |
| `ffmpeg`         | `9.1`       |
| `glslang`        | `16.7.0`    |
| `libplacebo`     | `7.387.0`   |
| `libxml2`        | `2.15.4`    |
| `mbedtls`        | `3.6.8`     |
| `mimalloc`       | `3.7.2`     |
| `MoltenVK`       | `1.4.2`     |
| `mpv`            | `0.42.0`    |
| `shaderc`        | `2026.5`    |
| `spirv-cross`    | `1.4.363.0` |
| `spirv-headers`  | `fb1379425` |
| `spirv-tools`    | `2026.5`    |
| `vulkan-headers` | `1.4.371`   |
| `vulkan-loader`  | `1.4.371`   |
| `zlib`           | `1.4`       |

Vulkan-Loader uses the same release as Vulkan-Headers. The SPIRV-Headers revision is shared by [shaderc](https://github.com/google/shaderc/blob/v2026.5/DEPS), [glslang](https://github.com/KhronosGroup/glslang/blob/16.7.0/known_good.json) and [SPIRV-Tools](https://github.com/KhronosGroup/SPIRV-Tools/blob/v2026.5/DEPS). SPIRV-Cross uses the Vulkan SDK tag.

The full list of pinned libraries and checksums is in [sources/dependencies.yml](sources/dependencies.yml).

## Toolchains

- Android: `NDK r30` (`30.0.16248370`), `API 21`
- iOS, macOS: `Xcode 16`
- Linux: system `gcc`
- Windows: [llvm-mingw 20261202](https://github.com/mstorsjo/llvm-mingw/releases/tag/20261202)
